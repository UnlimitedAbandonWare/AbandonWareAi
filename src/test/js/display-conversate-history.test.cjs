const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const ROOT=process.env.DISPLAY_TEST_ROOT||path.resolve(__dirname,'../../..');
const APP=path.join(ROOT,'main/resources/static/assets/display/app.js');
const KEY='awx.display.settings.live';
const CONTEXT_PATCH={historyEnabled:false,topicResetEnabled:true,historyWindowMs:60000,historyMaxChars:500,historyMaxTokens:200};

function memoryStorage(){const data=new Map();return {data,getItem:k=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k)};}
function node(){
 const n={tagName:'DIV',textContent:'',checked:false,disabled:false,hidden:false,children:[],dataset:{},files:[],
  style:{setProperty(name,value){this[name]=value;}},classList:{toggle(){}},attributes:{},clientWidth:320,src:'about:blank',open:false,placeholder:'',
  setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(name){delete this[name];},
  addEventListener(event,fn){this[event]=fn;},removeEventListener(){},focus(){if(this.ownerDocument)this.ownerDocument.activeElement=this;},click(){this.onclick?.({target:this,preventDefault(){}});},querySelectorAll(){return [];},
  append(...rows){for(const row of rows)row.parentElement=this;this.children.push(...rows);},appendChild(row){this.append(row);},replaceChildren(...rows){this.children=[...rows];},
  add(option){this.children.push(option);},remove(){},
  dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},
  querySelector(){return null;},getClientRects:()=>[]};
 Object.defineProperty(n,'value',{get(){return n._value??'';},set(v){n._value=String(v??'');}});
 Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
 return n;
}
class Option{constructor(text,value){this.tagName='OPTION';this.textContent=text;this.value=String(value??'');}}

// Fresh module + DOM per open() sharing one storage = close/reopen + reload simulation.
function open(storage,{search='?mode=phone-test&r1=1',lensReply}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],handlers={};
 const effects={generation:0,photo:0,focusClose:0,audioStop:0,captureStop:0};
 const get=id=>{if(!nodes.has(id)){const n=node();n.id=id;n.ownerDocument=context.document;nodes.set(id,n);}return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{effects.audioStop++;},submit:async()=>{effects.generation++;},focusRequest:async route=>{if(route.startsWith('snapshot/'))effects.photo++;},
  hints:async e=>{hintCalls.push(e);client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});client.state.testStatus.relay={...client.state.testStatus.relay,enabled,segmentSeconds:segment};},
  lensSettings:async(patch,reset)=>{lensCalls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   return lensReply?lensReply({patch,reset},lensCalls.length):{testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){effects.captureStop++;},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 let change=()=>{};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},
  NovaFocusControls:{mount:()=>({update(){},active:()=>client.state.focus?.active===true,close:async()=>{effects.focusClose++;}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,
  document:{body:Object.assign(node(),{hasAttribute:()=>false}),getElementById:get,querySelectorAll(){return [];},createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();el.ownerDocument=context.document;Object.defineProperty(el,'id',{get(){return el._id||'';},set(value){el._id=value;nodes.set(value,el);}});return el;},addEventListener(){},visibilityState:'visible',hidden:false},
  navigator:{bluetooth:{}},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=> 'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 context.self=host;host.document=context.document;context.document.body.ownerDocument=context.document;
 const summary=get('history-summary');summary.tagName='SUMMARY';get('conversation-history').querySelector=selector=>selector==='summary'?summary:null;
 summary.click=()=>{const panel=get('conversation-history');panel.open=!panel.open;panel.dispatchEvent({type:'toggle'});};
 vm.createContext(context);
 for(const file of ['display-input-arbiter.js','display-remote-input.js'])vm.runInContext(fs.readFileSync(path.join(ROOT,'main/resources/static/assets/display',file),'utf8'),context);
 vm.runInContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,effects,document:context.document,
  async remote(gesture){const result=host.AW_INPUT.ingest({source:'RING',type:'gesture',value:gesture});await flush();return result;},
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

const historyText=h=>h.get('conversation-history-list').children.map(a=>a.children.map(p=>p.textContent).join('\n')).join('\n');
const showHistory=async h=>{const p=h.get('conversation-history');p.open=true;assert.equal(typeof p.toggle,'function','native details history must be wired');p.toggle();await flush();};
const cap=(id,text,revision=1)=>({utteranceId:id,revision,isFinal:true,rolling:true,text});
test('live hide keeps seen text in ephemeral history and does not stop capture',async()=>{
 const storage=memoryStorage(),h=open(storage);let stops=0;h.capture.stop=()=>{stops++;};
 await h.ready({caption:cap('one','합성 이전 전사'),hint:{requestId:'h1',text:'합성 이전 도움말'}});
 await h.ready({caption:null,hint:null});await showHistory(h);
 assert.match(historyText(h),/합성 이전 전사/);assert.match(historyText(h),/합성 이전 도움말/);assert.equal(stops,0);
 assert.ok(!JSON.stringify([...storage.data]).includes('합성 이전'),'raw viewed content is not persisted');
});
test('open history stays fixed while new content arrives; refresh is explicit',async()=>{
 const h=open(memoryStorage());await h.ready({caption:cap('one','합성 첫 전사')});await showHistory(h);
 const list=h.get('conversation-history-list');list.scrollTop=123;const before=historyText(h);
 await h.ready({caption:cap('two','합성 다음 전사')});assert.equal(historyText(h),before);assert.equal(list.scrollTop,123);
 await h.get('conversation-history-refresh').onclick();assert.match(historyText(h),/합성 다음 전사/);assert.equal(list.scrollTop,123);
});
test('duplicate polls do not duplicate records and same utterance revision updates',async()=>{
 const h=open(memoryStorage());await h.ready({caption:cap('one','합성 첫 전사')});await h.ready({caption:cap('one','합성 첫 전사')});await showHistory(h);
 assert.equal(h.get('conversation-history-list').children.length,1);
 h.get('conversation-history').open=false;await h.ready({caption:cap('one','합성 첫 교정',2)});await showHistory(h);
 assert.equal(h.get('conversation-history-list').children.length,1);assert.match(historyText(h),/합성 첫 교정/);assert.doesNotMatch(historyText(h),/합성 첫 전사/);
});
test('history is bounded and session/epoch change removes previous content',async()=>{
 const h=open(memoryStorage());for(let i=0;i<45;i++)await h.ready({caption:cap('u'+i,'합성 기록 '+i)});await showHistory(h);
 assert.equal(h.get('conversation-history-list').children.length,40);assert.doesNotMatch(historyText(h),/합성 기록 0\n/);assert.match(historyText(h),/합성 기록 44/);
 await h.ready({assistId:'other-synthetic-session',epoch:2,caption:null,hint:null});assert.equal(historyText(h),'');
});

const noHistoryEffects=h=>assert.deepEqual(h.effects,{generation:0,photo:0,focusClose:0,audioStop:0,captureStop:0});
async function remoteHistory(h){h.get('history-summary').focus();const r=await h.remote('single_tap');assert.equal(r.action,'SELECT');assert.equal(h.get('conversation-history').open,true,'SELECT opens the focused history summary');}
test('RING opens existing history, swipes records and selects the matching body without generation',async()=>{
 const h=open(memoryStorage());await h.ready({hint:{requestId:'h1',text:'합성 첫 답변'}});await h.ready({hint:{requestId:'h2',text:'합성 둘째 답변'}});
 await remoteHistory(h);assert.equal(h.get('conversation-history-list').children.length,2);
 const down=await h.remote('swipe_down');assert.equal(down.action,'SCROLL_DOWN');
 await h.remote('single_tap');
 assert.equal(h.get('conversation-history-detail').hidden,false,'SELECT must open a readable body');
 assert.equal(h.get('conversation-history-detail').dataset.historyId,'hint:h2');
 assert.equal(h.get('conversation-history-body').textContent,'합성 둘째 답변');noHistoryEffects(h);
});
test('RING selection stays in bounds for one or multiple records',async()=>{
 for(const count of [1,3]){const h=open(memoryStorage());for(let i=0;i<count;i++)await h.ready({hint:{requestId:'h'+i,text:'합성 답변 '+i}});
  await remoteHistory(h);for(let i=0;i<6;i++)await h.remote('swipe_up');await h.remote('single_tap');
  assert.equal(h.get('conversation-history-detail').dataset.historyId,'hint:h0');assert.equal(h.get('conversation-history-body').textContent,'합성 답변 0');
  await h.remote('double_tap');for(let i=0;i<6;i++)await h.remote('swipe_down');await h.remote('single_tap');
  assert.equal(h.get('conversation-history-detail').dataset.historyId,'hint:h'+(count-1));assert.equal(h.get('conversation-history-body').textContent,'합성 답변 '+(count-1));noHistoryEffects(h);
 }
});
test('RING reader retains selected old body across new polls and explicit latest return closes it',async()=>{
 const storage=memoryStorage(),h=open(storage);await h.ready({hint:{requestId:'old',text:'합성 보존 답변'}});await remoteHistory(h);await h.remote('single_tap');
 const detail=h.get('conversation-history-detail'),body=h.get('conversation-history-body');
 await h.ready({hint:{requestId:'new',text:'합성 최신 답변'}});await h.ready({hint:{requestId:'old',text:'합성 수정된 원본'}});
 assert.equal(detail.dataset.historyId,'hint:old');assert.equal(body.textContent,'합성 보존 답변');
 await h.remote('swipe_down');assert.equal(detail.dataset.historyId,'hint:old');assert.equal(body.textContent,'합성 보존 답변');
 assert.ok(!JSON.stringify([...storage.data]).includes('합성'),'no viewed text persistence');
 h.get('conversation-history-live').click();assert.equal(h.get('conversation-history').open,false,'explicit live control returns to the live surface');noHistoryEffects(h);
});
test('empty RING history consumes navigation and BACK without sending, capture or closing Focus',async()=>{
 const h=open(memoryStorage());await h.ready({caption:null,hint:null});await remoteHistory(h);
 for(const gesture of ['swipe_up','swipe_down','single_tap'])await h.remote(gesture);
 assert.equal(h.get('conversation-history-list').children.length,0);assert.equal(h.get('conversation-history-detail').hidden,true);
 await h.ready({focus:{active:true},caption:null,hint:null});const back=await h.remote('double_tap');assert.equal(back.action,'BACK');
 assert.equal(h.get('conversation-history').open,false);noHistoryEffects(h);
});
test('RING BACK returns body to list, then live, without stopping audio',async()=>{
 const h=open(memoryStorage());await h.ready({hint:{requestId:'a',text:'합성 답변'}});await remoteHistory(h);await h.remote('single_tap');
 await h.remote('double_tap');assert.equal(h.get('conversation-history').open,true);assert.equal(h.get('conversation-history-list').hidden,false);assert.equal(h.get('conversation-history-detail').hidden,true);
 await h.remote('double_tap');assert.equal(h.get('conversation-history').open,false);noHistoryEffects(h);
});
test('history scope replacement removes old reader body and hidden RING input cannot change selection',async()=>{
 const h=open(memoryStorage());await h.ready({hint:{requestId:'a',text:'합성 이전 범위'}});await remoteHistory(h);await h.remote('single_tap');
 h.document.hidden=true;await h.remote('double_tap');assert.equal(h.get('conversation-history-detail').hidden,false);h.document.hidden=false;
 await h.ready({assistId:'next-scope',epoch:2,caption:null,hint:null});
 assert.equal(h.get('conversation-history').open,false);assert.equal(h.get('conversation-history-body').textContent,'');assert.equal(h.get('conversation-history-detail').hidden,true);noHistoryEffects(h);
});
