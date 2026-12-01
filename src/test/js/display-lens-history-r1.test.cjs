const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const ROOT=process.env.DISPLAY_TEST_ROOT||path.resolve(__dirname,'../../..');
const flush=()=>new Promise(setImmediate);
// Real receiver and arbiter; accepted Lens polls only. Focus projection is an interface
// stub because those two product files are owned and edited by another session.
function lensPage(storage=new Map()){
 const nodes={},events={},timers=new Map(),requests=[];let next=0,reply={conversation:'',hint:''},statusCode=200;
 const doc={hidden:false,addEventListener(name,fn){(events[name]||=[]).push(fn);},removeEventListener(){},getElementById:id=>nodes[id]||null,querySelector:()=>nodes.stage,createElement:tag=>node(tag)};
 function node(tag='div'){
  const n={tagName:tag.toUpperCase(),textContent:'',hidden:false,children:[],dataset:{},className:'',type:'',attributes:{},style:{setProperty(name,v){this[name]=v;}},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
   setAttribute(name,v){this.attributes[name]=String(v);},appendChild(c){c.parentElement=n;n.children.push(c);return c;},append(...cs){cs.forEach(c=>n.appendChild(c));},remove(){},replaceChildren(...cs){n.children=[];cs.forEach(c=>n.appendChild(c));}};
  Object.defineProperty(n,'id',{get:()=>n._id||'',set:id=>{n._id=id;nodes[id]=n;}});
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;
 }
 for(const id of ['stage','transcript','hint','status','nova-focus','nova-status','nova-draft','nova-question','nova-answer','gesture-pick','luna-tp','luna-title','luna-body','luna-page','luna-scripts'])node().id=id;
 doc.body=node();nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.clientHeight=390;nodes['luna-body'].clientHeight=200;
 nodes['gesture-pick'].hidden=nodes['luna-tp'].hidden=nodes['luna-scripts'].hidden=true;
 const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:'?r1=1'},URLSearchParams,URL,AbortController,Intl,Date,navigator:{bluetooth:{}},console:{debug(){},warn(){}},
  localStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
  setTimeout(fn,ms){timers.set(++next,{fn,ms});return next;},clearTimeout:id=>timers.delete(id),requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},
  addEventListener(name,fn){(events[name]||=[]).push(fn);},
  NovaFocus:{createProjection({panel}){let active=false;return {update(f){active=f?.active===true;panel.hidden=!active;return active;},isActive:()=>active,visibility(){},dispose(){active=false;}};},receiptSender:()=>()=>{}},
  async fetch(url,opts){const body=JSON.parse(opts.body);requests.push({url,body});
   if(url==='/api/assist/display/lens/text')return {ok:statusCode===200,status:statusCode,json:async()=>reply};
   if(url==='/api/assist/display/lens/gesture')return {ok:true,status:200,json:async()=>({accepted:true})};
   throw Error('unexpected_mock_route');}};
 doc.defaultView=host;host.window=host;host.self=host;host.globalThis=host;vm.createContext(host);
 for(const name of ['../../js/vendor/chat/marked-18.0.14.min.js','display-input-arbiter.js','display-remote-input.js','meta/luna-teleprompter.js','meta/receiver.js'])vm.runInContext(fs.readFileSync(path.join(ROOT,'main/resources/static/assets/display',name),'utf8'),host);
 return {host,doc,nodes,events,requests,timers,storage,
  async set(value,status=200){reply=value;statusCode=status;await host.DisplayReceiver.current.poll();await flush();},
  async remote(value){const r=host.AW_INPUT.ingest({source:'RING',type:'gesture',value});await flush();return r;},
  async key(key){let prevented=false;for(const fn of events.keydown||[])fn({key,preventDefault(){prevented=true;}});await flush();return prevented;},
  async fire(ms){for(const [id,t]of [...timers])if(t.ms===ms){timers.delete(id);t.fn();}await flush();},
  nonReadCalls:()=>requests.filter(r=>r.url!=='/api/assist/display/lens/text')};
}
const focus=(extra={})=>({active:false,phase:'ARMED',gesture:{enabled:false},...extra});
const frame=(id,text,extra={})=>({conversation:'합성 질문',hint:text,hintId:id,focus:focus(),...extra});
const allText=n=>!n||n.hidden?'':String(n.textContent||'')+(n.children||[]).map(allText).join(' ');
const panel=p=>p.nodes['lens-history'];
const assertReadOnly=p=>assert.equal(p.nonReadCalls().length,0,'history cannot regenerate, capture, ACK or send a focus gesture');

test('RING SELECT opens Lens history and chooses the matching received answer',async()=>{
 const p=lensPage();await p.set(frame('a','합성 첫 답변'));await p.set(frame('b','합성 둘째 답변'));
 const first=await p.remote('single_tap');assert.equal(first.action,'SELECT');assert.ok(panel(p),'Lens history surface must exist');assert.equal(panel(p).hidden,false);
 assert.equal(p.nodes['lens-history-list'].children.length,2);assert.equal(p.nodes.hint.hidden,true);
 await p.remote('swipe_down');await p.remote('single_tap');
 assert.equal(panel(p).dataset.historyId,'b');assert.equal(p.nodes['lens-history-answer'].textContent,'합성 둘째 답변');assertReadOnly(p);
});
test('empty Lens list consumes up/down/SELECT/BACK without requests',async()=>{
 const p=lensPage();await p.set(frame('',''));await p.remote('single_tap');assert.ok(panel(p));assert.equal(panel(p).hidden,false);
 for(const g of ['swipe_up','swipe_down','single_tap'])await p.remote(g);
 assert.equal(p.nodes['lens-history-list'].children.length,0);assert.match(allText(panel(p)),/아직.*답변/);
 const back=await p.remote('double_tap');assert.equal(back.action,'BACK');assert.equal(panel(p).hidden,true);assertReadOnly(p);
});
test('Lens list bounds hold for one and multiple answers; row identity matches body',async()=>{
 for(const count of [1,3]){const p=lensPage();for(let i=0;i<count;i++)await p.set(frame('r'+i,'합성 답변 '+i));await p.remote('single_tap');
  for(let i=0;i<8;i++)await p.remote('swipe_up');await p.remote('single_tap');assert.equal(panel(p).dataset.historyId,'r0');assert.equal(p.nodes['lens-history-answer'].textContent,'합성 답변 0');
  await p.remote('double_tap');for(let i=0;i<8;i++)await p.remote('swipe_down');await p.remote('single_tap');
  assert.equal(panel(p).dataset.historyId,'r'+(count-1));assert.equal(p.nodes['lens-history-answer'].textContent,'합성 답변 '+(count-1));assertReadOnly(p);
 }
});
test('new answer and same-id revision cannot replace the open Lens history snapshot',async()=>{
 const p=lensPage();await p.set(frame('old','합성 고정 답변'));await p.remote('single_tap');await p.remote('single_tap');
 // Same-current-id revisions are supported; retired ids cannot resurrect after a successor.
 const before=p.nodes['lens-history-answer'].textContent;await p.set(frame('old','합성 수정 원문'));await p.set(frame('new','합성 최신 답변'));
 assert.equal(panel(p).dataset.historyId,'old');assert.equal(p.nodes['lens-history-answer'].textContent,before);
 await p.remote('double_tap');assert.equal(p.nodes['lens-history-list'].children.length,1,'open list remains a snapshot');
 await p.remote('double_tap');assert.equal(panel(p).hidden,true);assert.equal(p.nodes.hint.hidden,false);assert.match(p.nodes.hint.textContent,/합성 최신 답변/);assert.equal(p.host.DisplayReceiver.current.state.hintId,'new');assertReadOnly(p);
});
test('selected long answer pages with RING without changing its answer identity',async()=>{
 const p=lensPage();await p.set(frame('long',Array.from({length:24},(_,i)=>'합성 문장 '+i+' 끝.').join(' ')));
 await p.remote('single_tap');await p.remote('single_tap');assert.ok(panel(p));const first=p.nodes['lens-history-answer'].textContent;
 await p.remote('swipe_down');assert.equal(panel(p).dataset.historyId,'long');assert.notEqual(p.nodes['lens-history-answer'].textContent,first);
 await p.remote('swipe_up');assert.equal(p.nodes['lens-history-answer'].textContent,first);assertReadOnly(p);
});
test('Focus closes the Lens history surface and never contributes its retained hint to history',async()=>{
 const p=lensPage();await p.set(frame('conv','합성 대화 답변'));await p.remote('single_tap');await p.remote('single_tap');
 await p.set(frame('focus-only','합성 포커스 프레임',{focus:focus({active:true,phase:'PRESENTING'})}));assert.ok(panel(p));assert.equal(panel(p).hidden,true);
 for(const g of ['swipe_up','swipe_down','single_tap'])await p.remote(g);assert.equal(panel(p).hidden,true);assertReadOnly(p);
 await p.remote('double_tap');assert.equal(panel(p).hidden,true);
 const writes=p.nonReadCalls();assert.equal(writes.length,1,'only the explicit active-mode exit may send a command');
 assert.equal(writes[0].url,'/api/assist/display/lens/gesture');assert.equal(writes[0].body.pick,'close');
 assert.deepEqual(writes[0].body,{pick:'close',token:'a'.repeat(64)},'same synthetic capability and exact close payload are preserved');
 assert.deepEqual(Object.keys(writes[0].body).sort(),['pick','token']);
 await p.set(frame('',''));await p.remote('single_tap');assert.equal(p.nodes['lens-history-list'].children.length,1,'only the actual accepted Conversate frame is stored');
 await p.remote('single_tap');assert.equal(panel(p).dataset.historyId,'conv');assert.equal(p.nodes['lens-history-answer'].textContent,'합성 대화 답변');
});
test('history display masks web locators, preserves ordinary math and never changes raw Lens hint',async()=>{
 const p=lensPage(),raw='핵심 Δx·Δp ≥ ħ/2. https://example.invalid/p_(x). 코드 a * b >= c.';await p.set(frame('math',raw));await p.remote('single_tap');await p.remote('single_tap');
 assert.ok(panel(p));assert.equal(p.host.DisplayReceiver.current.state.hint,raw);const text=allText(panel(p));assert.doesNotMatch(text,/https?:|www\./i);assert.match(text,/Δx·Δp ≥ ħ\/2/);assert.match(text,/a \* b >= c/);assertReadOnly(p);
});
test('known search/diagnostic carriers and URL-only cards show a truthful absence notice',async()=>{
 for(const raw of ['## 검색 결과 요약\nReddit original snippet\nPlan: test Mode: test Aux: test Guard: test WebFailSoft: test\nhttps://example.invalid/source','https://example.invalid/only']){
  const p=lensPage();await p.set(frame('unsafe',raw));await p.remote('single_tap');await p.remote('single_tap');assert.ok(panel(p));
  assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assert.match(allText(panel(p)),/표시할 답변 본문이 없습니다/);assert.doesNotMatch(allText(panel(p)),/Reddit|snippet|Plan:|Mode:|Guard:|https?:/i);assertReadOnly(p);
 }
});
test('terminal permission loss clears history; refresh starts empty and no answer text is persisted',async()=>{
 const storage=new Map(),p=lensPage(storage);await p.set(frame('private','합성 이전 원문'));await p.remote('single_tap');await p.remote('single_tap');
 assert.ok(panel(p));assert.ok(!JSON.stringify([...storage]).includes('합성 이전 원문'));
 await p.set(null,403);assert.equal(panel(p).hidden,true);assert.equal(p.nodes['lens-history-answer'].textContent,'');
 await p.remote('single_tap');assert.equal(panel(p).hidden,true);assertReadOnly(p);
 const fresh=lensPage(storage);await fresh.set(frame('',''));await fresh.remote('single_tap');assert.equal(fresh.nodes['lens-history-list'].children.length,0);
});
test('duplicate polls stay bounded and hidden Lens cannot change the chosen record',async()=>{
 const p=lensPage();for(let i=0;i<44;i++)await p.set(frame('a'+i,'합성 답변 '+i));await p.set(frame('a43','합성 답변 43'));
 await p.remote('single_tap');await p.remote('single_tap');assert.ok(panel(p));assert.equal(panel(p).dataset.historyId,'a4','the oldest retained record proves the 40-answer bound');
 p.doc.hidden=true;const before=p.nodes['lens-history-answer'].textContent;await p.remote('swipe_down');await p.remote('double_tap');assert.equal(panel(p).hidden,false);assert.equal(p.nodes['lens-history-answer'].textContent,before);p.doc.hidden=false;assertReadOnly(p);
});
test('a URL followed only by sentence punctuation cannot masquerade as an answer body',async()=>{
 for(const raw of ['https://example.invalid/only.','[출처](https://example.invalid/only).']){
  const p=lensPage();await p.set(frame('punctuation-only',raw));await p.remote('single_tap');await p.remote('single_tap');
  assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assert.equal(p.nodes['lens-history-answer'].textContent,'표시할 답변 본문이 없습니다.');assertReadOnly(p);
 }
});

async function readWholeAnswer(p){
 const parts=[p.nodes['lens-history-answer'].textContent];
 for(let i=0;i<128;i++){const before=p.nodes['lens-history-status'].textContent;await p.remote('swipe_down');if(p.nodes['lens-history-status'].textContent===before)break;parts.push(p.nodes['lens-history-answer'].textContent);}
 return parts.join(' ');
}
test('observed Edge prose heading and emphasis are readable in live and history with raw hint preserved',async()=>{
 const p=lensPage(),raw='### 핵심 안내\n**전원을 먼저 확인하세요.**\n대기 후 다시 질문하세요.'.replace(/\\n/g,'\n');
 await p.set(frame('edge-prose',raw));assert.doesNotMatch(p.nodes.hint.textContent,/###|\*\*/);assert.match(p.nodes.hint.textContent,/핵심 안내.*전원을 먼저 확인하세요/);
 await p.remote('single_tap');await p.remote('single_tap');const text=await readWholeAnswer(p);
 assert.doesNotMatch(text,/###|\*\*/);assert.match(text,/핵심 안내.*전원을 먼저 확인하세요.*대기 후 다시 질문하세요/);assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assertReadOnly(p);
});
test('observed standalone diagnostic channel keeps only its explicitly labelled answer',async()=>{
 const p=lensPage(),raw='**진단(Plan/Mode/Aux/Guard/WebFailSoft)**\n검색 상태: 합성 테스트\n핵심: 전원을 먼저 확인하세요.'.replace(/\\n/g,'\n');
 await p.set(frame('edge-diag',raw));assert.doesNotMatch(p.nodes.hint.textContent,/진단|Plan|Mode|Guard|검색 상태|\*\*/);assert.match(p.nodes.hint.textContent,/전원을 먼저 확인하세요/);
 await p.remote('single_tap');await p.remote('single_tap');assert.equal(await readWholeAnswer(p),'전원을 먼저 확인하세요.');assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assertReadOnly(p);
});
test('prose formatting preserves literal fenced code and inline math rather than deleting their symbols',async()=>{
 const p=lensPage(),raw=['### 풀이','불확실하면 전원을 끄지 말고 확인하세요.','```text','### literal','**literal**','Plan: literal Mode: literal','## 검색 결과 요약','```','수식: \\(\\Delta x \\cdot \\Delta p \\ge \\hbar/2\\), x_1 * x_2, a >= b.'].join('\n').replace(/\\n/g,'\n');
 await p.set(frame('code-and-math',raw));await p.remote('single_tap');await p.remote('single_tap');const text=await readWholeAnswer(p);
 assert.match(text,/불확실하면 전원을 끄지 말고 확인하세요/);assert.match(text,/### literal/);assert.match(text,/\*\*literal\*\*/);assert.match(text,/Plan: literal Mode: literal/);assert.match(text,/## 검색 결과 요약/);
 assert.ok(text.includes('\\(\\Delta x \\cdot \\Delta p \\ge \\hbar/2\\)'));assert.ok(text.includes('x_1 * x_2, a >= b.'));assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assertReadOnly(p);
});
test('explicit diagnostic separation preserves meaningful uncertainty before it and safety after the answer',async()=>{
 const p=lensPage(),raw=['정보가 불확실할 수 있습니다.','','**진단(Plan/Mode/Aux/Guard/WebFailSoft)**','검색 상태: 합성 테스트','답변: 전원을 먼저 확인하세요.','주의: 젖은 손으로 연결부를 만지지 마세요.'].join('\n').replace(/\\n/g,'\n');
 await p.set(frame('safety',raw));await p.remote('single_tap');await p.remote('single_tap');const text=await readWholeAnswer(p);
 assert.match(text,/정보가 불확실할 수 있습니다/);assert.match(text,/전원을 먼저 확인하세요/);assert.match(text,/젖은 손으로 연결부를 만지지 마세요/);assert.doesNotMatch(text,/Plan|Mode|Guard|검색 상태|\*\*/);assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assertReadOnly(p);
});
test('standalone diagnostic payload without an explicit answer does not promote a status line into prose',async()=>{
 const p=lensPage(),raw='**진단(Plan/Mode/Aux/Guard/WebFailSoft)**\n검색 상태: 합성 테스트'.replace(/\\n/g,'\n');
 await p.set(frame('diag-only',raw));await p.remote('single_tap');await p.remote('single_tap');assert.equal(p.nodes['lens-history-answer'].textContent,'표시할 답변 본문이 없습니다.');assert.equal(p.host.DisplayReceiver.current.state.hint,raw);assertReadOnly(p);
});

for(const mode of ['Focus','Luna'])test('late Lens history button selection cannot reopen over '+mode,async()=>{
 const p=lensPage();await p.set(frame('conv','Prior Conversate answer'));await p.remote('single_tap');const lateSelect=p.nodes['lens-history-list'].children[0].onclick;assert.equal(typeof lateSelect,'function');
 const next=mode==='Focus'?focus({active:true,phase:'PRESENTING'}):focus({luna:{active:true,scriptIndex:0,scriptCount:1,version:1,title:'Synthetic script',text:'Luna script body.',titles:['Synthetic script']}});
 await p.set(frame('mode-only','Mode-era hint',{focus:next}));assert.equal(panel(p).hidden,true,'mode transition must first close the reader');await p.remote('single_tap');assert.equal(panel(p).hidden,true,'normal RING selection remains owned by the current mode');assertReadOnly(p);
 lateSelect();await flush();console.log('OBS',mode,'historyHidden',panel(p).hidden,'historyBody',p.nodes['lens-history-answer'].textContent,'focusHidden',p.nodes['nova-focus'].hidden,'lunaHidden',p.nodes['luna-tp'].hidden);assertReadOnly(p);assert.equal(panel(p).hidden,true,'stale pre-transition selection must not reopen history over '+mode);
});

test('late history selection from a closed snapshot cannot select a newly opened list',async()=>{
 const p=lensPage();await p.set(frame('old','Old core'));await p.remote('single_tap');const stale=p.nodes['lens-history-list'].children[0].onclick;
 await p.remote('double_tap');stale();await flush();assert.equal(panel(p).hidden,true,'closed list must remain closed');
 await p.set(frame('new','New core'));await p.remote('single_tap');assert.equal(p.nodes['lens-history-answer'].hidden,true);stale();await flush();assert.equal(p.nodes['lens-history-answer'].hidden,true,'old snapshot cannot select a new list');
 p.nodes['lens-history-list'].children[1].onclick();await flush();assert.equal(panel(p).dataset.historyId,'new');assert.equal(p.nodes['lens-history-answer'].textContent,'New core');assertReadOnly(p);
});
test('late button cannot select while the Lens document is hidden or after disposal',async()=>{
 const p=lensPage();await p.set(frame('a','Core'));await p.remote('single_tap');const stale=p.nodes['lens-history-list'].children[0].onclick;p.doc.hidden=true;stale();await flush();assert.equal(p.nodes['lens-history-answer'].hidden,true,'hidden reader must not select');
 p.doc.hidden=false;stale();await flush();assert.equal(p.nodes['lens-history-answer'].textContent,'Core','same valid list can select again when visible');p.host.DisplayReceiver.current.dispose();stale();await flush();assert.equal(panel(p).hidden,true,'disposed capability cannot reopen');assertReadOnly(p);
});
