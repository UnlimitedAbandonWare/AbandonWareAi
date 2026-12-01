const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=process.env.DISPLAY_APP_PATH||path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const KEY='awx.display.settings.live';
const LENS_V1={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};
const status=(lensDisplay,version)=>({relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensDisplay,lensSettingsScope:'owner:fixture',lensSettingsVersion:version});

function memoryStorage(){const data=new Map();return {data,getItem:k=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k)};}
function node(){
 const n={tagName:'DIV',textContent:'',checked:false,disabled:false,hidden:false,children:[],dataset:{},files:[],
  style:{setProperty(name,value){this[name]=value;}},classList:{toggle(){}},attributes:{},clientWidth:320,src:'about:blank',open:false,placeholder:'',
  setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(name){delete this[name];},
  addEventListener(event,fn){this[event]=fn;},removeEventListener(){},focus(){},
  append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},
  add(option){this.children.push(option);},remove(){},
  dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},
  querySelector(){return null;},getClientRects:()=>[]};
 Object.defineProperty(n,'value',{get(){return n._value??'';},set(v){n._value=String(v??'');}});
 Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
 return n;
}
class Option{constructor(text,value){this.tagName='OPTION';this.textContent=text;this.value=String(value??'');}}

function open(storage,{search='?mode=phone-test',lensReply}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],handlers={};
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{hintCalls.push(e);client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});client.state.testStatus.relay={...client.state.testStatus.relay,enabled,segmentSeconds:segment};},
  lensSettings:async(patch,reset)=>{lensCalls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   return lensReply?lensReply({patch,reset},lensCalls.length):{testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 let change=()=>{};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},
  NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:name=>name==='data-fold6-test'},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

for(const search of ['', '?mode=phone-test', '?mode=phone-test&debug=1'])test('ordinary companion hides diagnostic content '+search,async()=>{
 const page=open(memoryStorage(),{search});
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',subscribers:2,lastAckEventId:'fixture-ack-private',enabled:true,segmentSeconds:0}}});
 assert.equal(page.get('device-debug').hidden,true);
 assert.equal(page.get('debug-state').textContent,'','hidden diagnostics must not be populated');
 assert.equal(page.get('owner-status').hidden,true);
 assert.equal(page.get('owner-status').textContent,'');
 assert.doesNotMatch(page.get('display-status').textContent,/Owner|ACK|fixture-ack-private|THIS DEVICE|READ ONLY|\{/);
 assert.ok(page.get('display-status').textContent.length>0,'connection guidance stays available');
});
test('explicit isolated test channel retains diagnostic controls',async()=>{
 const page=open(memoryStorage(),{search:'?mode=phone-test&clientRole=test&channel=fixture'});
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',subscribers:1,lastAckEventId:'fixture-ack',enabled:true,segmentSeconds:0}}});
 assert.equal(page.get('device-debug').hidden,false);
 assert.equal(page.get('owner-status').hidden,false);
 assert.match(page.get('owner-status').textContent,/Event Owner/);
 assert.match(page.get('display-status').textContent,/fixture-ack/);
 assert.ok(page.get('debug-state').textContent.startsWith('{'));
});
test('ordinary companion keeps disconnected guidance and ownership enforcement',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:{eventOwner:'OTHER DEVICE',subscribers:0,enabled:true,segmentSeconds:0}}});
 assert.ok(page.get('display-status').textContent.length>0);
 assert.doesNotMatch(page.get('display-status').textContent,/Owner|ACK|OTHER DEVICE|READ ONLY/);
 assert.equal(page.get('broadcast').disabled,true,'presentation must not weaken ownership enforcement');
});
test('diagnostic markup starts hidden before app script runs',()=>{
 const html=fs.readFileSync(process.env.DISPLAY_HTML_PATH||path.resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
 assert.ok(/<details\b[^>]*\bid="device-debug"[^>]*\bhidden\b/.test(html));
 assert.ok(/<p\b[^>]*\bid="owner-status"[^>]*\bhidden\b/.test(html));
});


// B10: subscriber/relay metadata is software evidence, never hardware visibility.
const b10Relay=(patch={})=>({eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0,
 subscribers:1,generation:2,ownershipChangedAt:100,lastDisplayPushAt:120,
 lastDisplayAckAt:0,lastEventId:8,lastAckEventId:0,...patch});
const b10Status=page=>page.get('display-status').textContent;
test('B10 server connection and microphone OFF are independent stages',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({subscribers:0,lastDisplayPushAt:0})}});
 assert.equal(page.get('connection').textContent,'서버 연결됨');
 assert.equal(page.get('caption-label').textContent,'마이크 대기');
 assert.match(b10Status(page),/전송: 미확인/);
 assert.match(b10Status(page),/수신: 미확인/);
 assert.match(b10Status(page),/실제 착용: 미관측/);
});
test('B10 Connecting is not a connected transport even with retained metadata',async()=>{
 const page=open(memoryStorage());
 await page.ready({connection:'PREPARING',ready:false,testStatus:{relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.equal(page.get('connection').textContent,'서버 연결 중');
 assert.match(b10Status(page),/수신 화면 접속 미확인/);
 assert.match(b10Status(page),/전송: 미확인/);
 assert.match(b10Status(page),/수신: 미확인/);
});
test('B10 subscriber presence never proves glasses binding or DOM rendering',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({lastDisplayPushAt:0})}});
 assert.match(b10Status(page),/수신 화면 접속 관측/);
 assert.match(b10Status(page),/DOM 렌더: 미확인/);
 assert.match(b10Status(page),/실제 착용: 미관측/);
 assert.doesNotMatch(b10Status(page),/안경 연결됨|착용 확인|렌더 완료/);
});
test('B10 a scoped server response record does not manufacture receipt',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay()}});
 assert.match(b10Status(page),/전송: 응답 기록 있음/);
 assert.match(b10Status(page),/수신: 미확인/);
 assert.match(b10Status(page),/DOM 렌더: 미확인/);
});
test('B10 current-event ACK proves software receipt only',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/수신: 현재 이벤트 확인/);
 assert.match(b10Status(page),/DOM 렌더: 미확인/);
 assert.match(b10Status(page),/실제 착용: 미관측/);
});
test('B10 historical ACK is not promoted after event advance',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({lastAckEventId:7,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/수신: 미확인/);
});
test('B10 detached receiver cannot retain current receipt success',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/수신: 현재 이벤트 확인/);
 await page.ready({testStatus:{relay:b10Relay({subscribers:0,lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/수신: 미확인/);
});
test('B10 producer replacement does not reuse pre-ownership send or ACK',async()=>{
 const page=open(memoryStorage());
 await page.ready({epoch:2,testStatus:{relay:b10Relay({generation:3,ownershipChangedAt:200,lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/전송: 미확인/);
 assert.match(b10Status(page),/수신: 미확인/);
});
test('B10 missing generation or ownership time cannot mint send evidence',async()=>{
 for(const patch of [{generation:null},{generation:0},{ownershipChangedAt:null},{ownershipChangedAt:0}]){
  const page=open(memoryStorage());
  await page.ready({testStatus:{relay:b10Relay({...patch,lastAckEventId:8,lastDisplayAckAt:130})}});
  assert.match(b10Status(page),/전송: 미확인/);
  assert.match(b10Status(page),/수신: 미확인/);
 }
});
test('B10 absent zero malformed or out-of-order ACK remains unconfirmed',async()=>{
 for(const patch of [{lastAckEventId:0},{lastAckEventId:null},{lastAckEventId:'8'},
  {lastEventId:null},{lastEventId:0},{lastDisplayAckAt:0},{lastDisplayAckAt:null},{lastDisplayAckAt:119}]){
  const page=open(memoryStorage());
  await page.ready({testStatus:{relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130,...patch})}});
  assert.match(b10Status(page),/수신: 미확인/);
 }
});
test('B10 foreign producer is not this controls send/receipt proof',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({eventOwner:'OTHER CLIENT',lastAckEventId:8,lastDisplayAckAt:130})}});
 assert.match(b10Status(page),/전송: 미확인/);
 assert.match(b10Status(page),/수신: 미확인/);
 assert.equal(page.get('broadcast').disabled,true);
});
test('B10 unknown view-only receiver ACK is not labelled failure',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({subscribers:0,lastDisplayPushAt:null,lastAckEventId:null,lastDisplayAckAt:null})}});
 assert.match(b10Status(page),/수신: 미확인/);
 assert.doesNotMatch(b10Status(page),/실패|오류/);
});
test('B10 stale Focus phase/version or callback flag cannot mint DOM/wearing proof',async()=>{
 const page=open(memoryStorage());
 for(const phase of ['ANSWER_READY','PRESENTING','WAITING']){
  await page.ready({epoch:3,focus:{active:true,phase,answerVersion:9},testStatus:{
   relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130}),
   focus:{phase,answerVersion:1,hardwareRenderedObserved:true,evidenceBoundary:'dom_callback_only'}}});
  assert.match(b10Status(page),/DOM 렌더: 미확인/);
  assert.match(b10Status(page),/실제 착용: 미관측/);
 }
});
test('B10 ordinary stage projection exposes no raw text identifier token or address',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:b10Relay({lastAckEventId:8,lastDisplayAckAt:130,
  session:'synthetic-private-session',clientId:'synthetic-private-client',credentialPresence:true,
  url:'https://example.invalid/private',transcript:'synthetic-private-transcript'})}});
 assert.doesNotMatch(b10Status(page),/synthetic-private|https?:|ACK|Owner|THIS DEVICE|session|clientId|token|credentialPresence|\{|\}/);
 assert.equal(page.get('debug-state').textContent,'');
});
