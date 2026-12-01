const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const flush=()=>new Promise(setImmediate);
// mountLens 경로(실제 안경): #view 토큰 + 가짜 DOM. 루나 노드는 실제 마크업처럼 hidden으로 시작한다.
function lensPage(){
 const nodes={},events={},timers=new Map(),requests=[];let id=0;
 const doc={hidden:false,addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},getElementById:n=>nodes[n]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
 function node(){const n={textContent:'',hidden:false,children:[],className:'',dataset:{},type:'',style:{setProperty(){}},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
  appendChild(c){c.parent=n;n.children.push(c);},remove(){},replaceChildren(...c){n.children=[...c];}};
  Object.defineProperty(n,'lastElementChild',{get:()=>n.children.at(-1)});
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;}
 for(const name of ['stage','transcript','hint','status','nova-focus','nova-status','nova-draft','nova-question','nova-answer','gesture-pick','luna-tp','luna-title','luna-body','luna-page','luna-scripts'])nodes[name]=node();
 nodes['gesture-pick'].hidden=true;nodes['luna-tp'].hidden=true;nodes['luna-scripts'].hidden=true;
 nodes.stage.clientHeight=582;nodes.status.clientHeight=21;nodes.hint.clientHeight=390;nodes['luna-body'].clientHeight=200;
 let reply={conversation:'',hint:''},failure=null;
 const host={document:doc,location:{hash:'#view='+'a'.repeat(64),search:''},URLSearchParams,AbortController,Intl,Date,console:{debug(){}},getComputedStyle:()=>({lineHeight:'32.5px',fontSize:'26px'}),
  requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i),addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},
  async fetch(url,opts){const body=JSON.parse(opts.body);requests.push({url,body});
   if(url.endsWith('/lens/gesture'))return{ok:true,status:200,json:async()=>({accepted:true,pick:body.pick})};
   if(failure)throw failure;return{ok:true,status:200,json:async()=>reply};}};
 doc.defaultView=host;host.window=host;host.globalThis=host;
 vm.createContext(host);
 for(const path of ['display-focus-flow.js','display-focus.js','meta/luna-teleprompter.js','meta/receiver.js'])vm.runInContext(fs.readFileSync('main/resources/static/assets/display/'+path,'utf8'),host);
 const key=async k=>{let prevented=false;for(const fn of events.keydown||[])fn({key:k,preventDefault(){prevented=true;}});await flush();return prevented;};
 return {host,nodes,requests,events,timers,set(v){reply=v;failure=null;},key,
  async poll(){await host.DisplayReceiver.current.poll();await flush();},
  gestureCalls:()=>requests.filter(r=>r.url.endsWith('/lens/gesture')),
  firePickTimer(){[...timers.values()].filter(t=>t.ms===5000).at(-1)?.fn();},
  fireListTimer(){[...timers.values()].filter(t=>t.ms===3000).at(-1)?.fn();}};
}
// mount() 카드 경로(테스트/미리보기 수신기): clientRole=test, relay 채널. 루나 노드는 같은 마크업에 있다.
function cardPage(){
 const nodes={},events={},timers=new Map(),requests=[];let id=0;
 const doc={hidden:false,addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},getElementById:n=>nodes[n]||null,querySelector:()=>nodes.stage,createElement:()=>node()};
 function node(){const n={textContent:'',hidden:false,children:[],className:'',dataset:{},type:'',style:{setProperty(){}},classList:{toggle(){}},ownerDocument:doc,clientHeight:260,
  appendChild(c){c.parent=n;n.children.push(c);},remove(){},replaceChildren(...c){n.children=[...c];}};
  Object.defineProperty(n,'lastElementChild',{get:()=>n.children.at(-1)});
  Object.defineProperty(n,'scrollHeight',{get:()=>Math.max(1,Math.ceil(Array.from(n.textContent).length/12))*32.5});return n;}
 for(const name of ['stage','transcript','hint','status','nova-focus','nova-status','nova-draft','nova-question','nova-answer','gesture-pick','luna-tp','luna-title','luna-body','luna-page','luna-scripts'])nodes[name]=node();
 nodes['luna-tp'].hidden=true;nodes['luna-scripts'].hidden=true;nodes['gesture-pick'].hidden=true;
 nodes['luna-body'].clientHeight=200;
 let reply=null,failure=null;
 const host={document:doc,location:{hash:'',search:'?clientRole=test&channel=t1'},URLSearchParams,AbortController,Intl,Date,console:{debug(){}},getComputedStyle:()=>({lineHeight:'32.5px',fontSize:'26px'}),
  requestAnimationFrame(fn){fn(0);return 1;},cancelAnimationFrame(){},setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i),addEventListener(name,fn){(events[name]=events[name]||[]).push(fn);},
  async fetch(url,opts){const body=JSON.parse(opts.body);requests.push({url,body});
   if(failure)throw failure;return{ok:true,status:200,json:async()=>reply};}};
 doc.defaultView=host;host.window=host;host.globalThis=host;
 vm.createContext(host);
 for(const path of ['display-focus-flow.js','display-focus.js','meta/luna-teleprompter.js','meta/receiver.js'])vm.runInContext(fs.readFileSync('main/resources/static/assets/display/'+path,'utf8'),host);
 const key=async k=>{let prevented=false;for(const fn of events.keydown||[])fn({key:k,preventDefault(){prevented=true;}});await flush();return prevented;};
 return {host,nodes,requests,events,timers,set(v){reply=v;failure=null;},key,
  async poll(){await host.DisplayReceiver.current.poll();await flush();}};
}
const focusView=(extra={})=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',renderReceiptTicket:null,gesture:{pick:null,seq:0,enabled:false},...extra});
const lunaBlock=(over={})=>({active:true,scriptIndex:0,scriptCount:2,version:1,title:'첫째',text:'',titles:['첫째','둘째'],...over});
const lunaFocus=(gestureOn,luna)=>focusView({gesture:{pick:null,seq:0,enabled:gestureOn},luna});
const relayFocus=(luna)=>({serverId:'s1',eventId:1,generation:1,sentAt:1,enabled:true,producerConnected:true,caption:null,hint:null,focus:lunaFocus(true,luna)});

// A3: OFF 회귀 — luna 블록이 없으면 키 동작·힌트 페이징·선택창 항목이 전부 기존 그대로다.
test('OFF: luna 블록이 없으면 힌트 페이징·선택창·패널이 기존과 동일하다',async()=>{
 const p=lensPage();const longHint='가'.repeat(200);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:focusView()});await p.poll();
 for(const k of ['Enter','ArrowRight','ArrowDown','ArrowLeft','ArrowUp']){
  const before=p.nodes.hint.textContent,prevented=await p.key(k);
  assert.equal(prevented,true,k+' consumed');
  assert.notEqual(p.nodes.hint.textContent,before,k+' keeps moving the hint');
  assert.equal(p.nodes['luna-tp'].hidden,true,k+' never opens luna');}
 assert.equal(p.gestureCalls().length,0);
 p.set({conversation:'',hint:'',focus:lunaFocus(true,null)});await p.poll();
 await p.key('Enter');
 assert.deepEqual(Array.from(p.nodes['gesture-pick'].children.map(c=>c.dataset.pick)),['nova','devin'],'luna 블록이 없으면 루나 항목도 없다');
});

// 페이징: 문단 경계 우선 분할, 다음/이전, 양끝 클램프(순환 없음).
test('루나 표시 중 방향키는 대본 페이지를 넘기고 양끝에서 멈춘다',async()=>{
 const p=lensPage();
 const paras=[0,1,2,3].map(i=>'문단'+(i+1)+' '+'가나다라마바사아자차 '.repeat(3)).join('\n\n'); // 문단당 ~50자 → 4페이지
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:paras}))});await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,false,'텔레프롬프터 표시');
 assert.equal(p.nodes['luna-title'].textContent,'루나 · 첫째 · 1/2');
 const first=p.nodes['luna-body'].textContent;assert.ok(first.length>0);
 assert.match(p.nodes['luna-page'].textContent,/^1\/4$/,'4페이지로 분할');
 await p.key('ArrowRight');assert.notEqual(p.nodes['luna-body'].textContent,first);
 await p.key('ArrowDown');await p.key('ArrowRight');
 const last=p.nodes['luna-body'].textContent;assert.match(p.nodes['luna-page'].textContent,/^4\/4$/);
 await p.key('ArrowRight');assert.equal(p.nodes['luna-body'].textContent,last,'마지막 페이지에서 멈춤');
 await p.key('ArrowLeft');await p.key('ArrowUp');await p.key('ArrowLeft');
 assert.equal(p.nodes['luna-body'].textContent,first,'처음 페이지로 복귀');
 await p.key('ArrowLeft');assert.equal(p.nodes['luna-body'].textContent,first,'처음 페이지에서 멈춤');
});

// 대본 전환: 대본 2개 이상이면 핀치가 목록을 연다(좌우 이동·핀치 선택·3초 닫힘).
test('핀치는 대본 목록을 열고, 선택은 luna-script POST 1회 + 페이지 0',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:'첫째 본문'}))});await p.poll();
 assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes['luna-scripts'].hidden,false,'대본 목록 열림');
 assert.deepEqual(Array.from(p.nodes['luna-scripts'].children.map(c=>c.dataset.pick)),['luna-script-0','luna-script-1']);
 assert.equal(p.nodes['luna-scripts'].children[0].className,'gesture-item is-pick','현재 대본이 기본 선택');
 await p.key('ArrowRight');assert.equal(p.nodes['luna-scripts'].children[1].className,'gesture-item is-pick');
 await p.key('Enter');await flush();await flush();
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'luna-script-1');
 assert.equal(p.gestureCalls()[0].body.token,'a'.repeat(64));
 assert.equal(p.nodes['luna-scripts'].hidden,true,'선택 후 목록 닫힘');
});
test('대본 1개면 핀치는 목록 없이 소비만 하고, 3초 무입력은 목록만 닫는다',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({scriptCount:1,titles:['첫째'],text:'단일 대본'}))});await p.poll();
 const before=p.nodes['luna-body'].textContent;
 assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes['luna-scripts'].hidden,true,'목록이 열리지 않는다');
 assert.equal(p.nodes['luna-body'].textContent,before);
 assert.equal(p.gestureCalls().length,0);
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:'첫째 본문'}))});await p.poll();
 await p.key('Enter');assert.equal(p.nodes['luna-scripts'].hidden,false);
 p.fireListTimer();assert.equal(p.nodes['luna-scripts'].hidden,true,'3초 무입력 자동 닫힘');
 assert.equal(p.nodes['luna-tp'].hidden,false,'텔레프롬프터는 그대로');
 assert.equal(p.gestureCalls().length,0);
});

// 전환: focus가 활성으로 바뀌면 루나는 숨고 키는 focus 규칙으로 간다.
test('poll의 focus 활성 전환은 루나를 숨기고 키를 focus에 돌린다',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:'대본'}))});await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,false);
 p.set({conversation:'',hint:'',focus:focusView({active:true,phase:'LISTENING',draftText:'질문…',renderReceiptTicket:'b'.repeat(64),gesture:{pick:null,seq:0,enabled:false},luna:lunaBlock({active:false,title:null,text:null,titles:null,version:2})})});await p.poll();
 assert.equal(p.nodes['nova-focus'].hidden,false,'focus 오버레이 표시');
 assert.equal(p.nodes['luna-tp'].hidden,true,'루나 숨김');
 assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes['luna-scripts'].hidden,true);assert.equal(p.nodes['gesture-pick'].hidden,true);
});

// 음성/UI 닫기: poll의 luna.active=false가 원래 화면으로 복귀시킨다.
test('poll의 luna.active=false는 텔레프롬프터를 닫고 힌트 화면으로 돌아간다',async()=>{
 const p=lensPage();const longHint='가'.repeat(200);
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:lunaFocus(true,lunaBlock({text:'대본'}))});await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,false);assert.equal(p.nodes.hint.hidden,true,'표시 중에는 힌트가 숨는다');
 p.set({conversation:'',hint:longHint,hintId:'h1',display:{hintTtlMs:20000},focus:lunaFocus(true,lunaBlock({active:false,title:null,text:null,titles:null,version:2}))});await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,true);
 assert.equal(p.nodes.hint.hidden,false);assert.ok(p.nodes.hint.textContent.length>0,'힌트가 다시 표시된다');
});

// 선택창 연동: gestureTrigger+luna 모두 켜져야 '루나' 항목 — 띄우기 전용, 닫기 의미는 그대로.
test('picker: gesture+luna 모두 ON이어야 루나 항목이 보이고 선택은 luna pick만 보낸다',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({active:false,title:null,text:null,titles:null,version:0}))});await p.poll();
 await p.key('Enter');
 assert.deepEqual(Array.from(p.nodes['gesture-pick'].children.map(c=>c.dataset.pick)),['nova','devin','luna']);
 assert.equal(p.nodes['gesture-pick'].children[2].textContent,'루나');
 await p.key('ArrowRight');await p.key('ArrowRight');await p.key('Enter');await flush();await flush();
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'luna','루나 선택은 띄우기만 보낸다');
 assert.equal(p.nodes['luna-tp'].hidden,true,'선택창 선택 자체가 화면을 바꾸지는 않는다(서버 반영은 다음 poll)');
});

// 손짓으로 기능 on/off·닫기 없음: 표시 중 어떤 손짓으로도 텔레프롬프터는 닫히지 않는다.
test('루나 활성 중 어떤 손짓으로도 텔레프롬프터나 설정은 바뀌지 않는다',async()=>{
 const p=lensPage();
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:'대본 본문'}))});await p.poll();
 for(const k of ['ArrowLeft','ArrowUp','ArrowRight','ArrowDown','Enter']){
  await p.key(k);assert.equal(p.nodes['luna-tp'].hidden,false,k+'로도 닫히지 않는다');}
 assert.equal(p.nodes['luna-scripts'].hidden,false,'핀치는 대본 목록만 연다');
 await p.key('ArrowUp');
 assert.equal(p.nodes['luna-scripts'].hidden,true,'위는 목록만 닫는다');
 assert.equal(p.nodes['luna-tp'].hidden,false,'텔레프롬프터는 그대로');
 assert.equal(p.nodes['gesture-pick'].hidden,true,'루나 표시 중 선택창은 열리지 않는다');
 assert.equal(p.gestureCalls().filter(r=>r.body.pick==='luna'||r.body.pick==='close').length,0,'on/off·닫기 손짓 없음');
});

// 안전 렌더: 제어문자·HTML 대본은 textContent로만 그린다.
test('HTML이 섞인 대본도 textContent로만 렌더된다(innerHTML 금지)',async()=>{
 const p=lensPage();
 const evil='<img src=x onerror=alert(1)>\n줄<b>굵게</b>';
 p.set({conversation:'',hint:'',focus:lunaFocus(true,lunaBlock({text:evil,title:'<b>t</b>'}))});await p.poll();
 assert.equal(p.nodes['luna-body'].textContent,evil.trim());
 assert.equal(p.nodes['luna-title'].textContent,'루나 · <b>t</b> · 1/2');
 assert.equal(p.nodes['luna-body'].innerHTML,undefined);
 assert.equal(p.nodes['luna-title'].innerHTML,undefined);
});

// mount() 카드 표면의 두 번째 keydown도 같은 판정 함수를 거친다 — 카드 페이징으로 새지 않는다.
test('mount() 카드 표면에서도 루나 활성 중 손짓은 루나가 소비한다',async()=>{
 const p=cardPage();
 p.set(relayFocus(lunaBlock({text:'첫째 본문'})));await p.poll();
 assert.equal(p.nodes['luna-tp'].hidden,false,'카드 표면에서도 텔레프롬프터 표시');
 const cardText=p.nodes.transcript.textContent;
 assert.equal(await p.key('ArrowRight'),true);assert.equal(await p.key('Enter'),true);
 assert.equal(p.nodes.transcript.textContent,cardText,'card.move로 새지 않는다');
 assert.equal(p.nodes['luna-scripts'].hidden,false,'Enter는 대본 목록');
});

// 순수 함수: 문단 경계 우선·본문 보존·키 해석·선택창 항목.
test('LunaTeleprompter 순수 함수 계약',async()=>{
 const p=lensPage();const Luna=p.host.LunaTeleprompter;
 const fits=t=>Math.ceil(Array.from(t).length/12)*32.5<=200.75; // 가짜 측정: 6줄 한계
 const paras=['가'.repeat(30),'나'.repeat(30),'다'.repeat(30)].join('\n\n');
 const pages=Luna.splitScriptPages(paras,fits);
 assert.ok(pages.length>=2,'문단 경계에서 나뉜다');
 assert.equal(pages.join('').replace(/\s/g,''),paras.replace(/\s/g,''),'본문 보존');
 const huge='하'.repeat(500);const big=Luna.splitScriptPages(huge,fits);
 assert.ok(big.length>=4,'과대 단일 문단도 여러 페이지');
 assert.equal(big.join('').replace(/\s/g,''),huge,'잘림 없이 보존');
 assert.equal(Luna.splitScriptPages('',fits).length,0);
 assert.equal(Luna.resolveKey('a',{active:true,scriptCount:2,listOpen:false}),null);
 assert.equal(Luna.resolveKey('Enter',{active:false,scriptCount:2,listOpen:false}),null);
 assert.equal(Luna.resolveKey('Enter',{active:true,scriptCount:2,listOpen:false}),'openList');
 assert.equal(Luna.resolveKey('Enter',{active:true,scriptCount:1,listOpen:false}),'noop');
 assert.equal(Luna.resolveKey('ArrowUp',{active:true,scriptCount:2,listOpen:true}),'listClose');
 assert.equal(Luna.resolveKey('x',{active:true,scriptCount:2,listOpen:true}),'listClose');
 assert.equal(Luna.resolveKey('ArrowLeft',{active:true,scriptCount:2,listOpen:false}),'pagePrev');
 assert.deepEqual(Array.from(Luna.pickItems(false,true)),['nova','devin','luna']);
 assert.deepEqual(Array.from(Luna.pickItems(false,false)),['nova','devin']);
 assert.deepEqual(Array.from(Luna.pickItems(true,true)),['close']);
});

// 배선 회귀: meta/index.html에 루나 요소·스크립트·버전 범프가 들어갔는지 정적 확인.
test('meta/index.html은 루나 패널·목록·스크립트를 싣고 receiver.js 버전을 올린다',()=>{
 const html=fs.readFileSync('main/resources/static/assets/display/meta/index.html','utf8');
 for(const id of ['id="luna-tp"','id="luna-title"','id="luna-body"','id="luna-page"','id="luna-scripts"'])
  assert.ok(html.includes(id),id);
 assert.match(html,/luna-teleprompter\.js\?v=[a-z0-9-]+/,'순수 모듈 스크립트 태그');
 assert.match(html,/receiver\.js\?v=band-resplit-r12-20261020/,'receiver.js ?v= 범프');
});
