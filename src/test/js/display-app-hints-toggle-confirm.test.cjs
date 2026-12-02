const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(process.env.DISPLAY_APP_PATH||path.join(__dirname,'../../../main/resources/static/assets/display/app.js'));
const KEY='awx.display.settings.live';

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

// app.js:378/386 — 수동 컨트롤(힌트 토글·구간 적용)이 한 필드만 서버와 맞춘 뒤 confirmedAssistId를 찍으면
// 같은 세션 재로드가 :227 adopt-분기로 가서 아직 미조정된 캐시 필드를 서버 에코로 덮어 잃는다.
// confirmedAssistId는 복원 블록(:235, 모든 리플레이 성공 시)만 찍어야 한다.
function open(storage,{search='?mode=phone-test',lensReply,hintsError,relayError}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],handlers={};
 let hintsFailed=false,relayFailed=false;
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{hintCalls.push(e);if(hintsError&&!hintsFailed){hintsFailed=true;throw hintsError;}client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});
   if(!(segment===0||(Number.isInteger(segment)&&segment>=5&&segment<=60)))throw Error('invalid_segment_seconds');
   if(relayError&&!relayFailed){relayFailed=true;throw relayError;}
   client.state.testStatus.relay={...client.state.testStatus.relay,enabled,segmentSeconds:segment};},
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
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}
const rateLimited=()=>Object.assign(Error('display_rate_limited'),{status:429});

test('a hints tap after a failed segment replay must not confirm the session (cached segment kept on reload)',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage,{relayError:rateLimited()});
 await page.ready({assistId:'new-session-a1a1'});
 assert.deepEqual(page.hintCalls,[true],'hints replay succeeded');
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'segment replay attempted exactly once (no retry on 429)');
 assert.equal(page.stored().confirmedAssistId,undefined,'partial restore must not confirm the session');
 await page.get('hints').onclick();
 assert.deepEqual(page.hintCalls,[true,false],'hints tap toggled once');
 assert.equal(page.stored().hints,false,'tap still saves the hints preference');
 assert.equal(page.stored().confirmedAssistId,undefined,'hints tap must not stamp confirmedAssistId');
 const page2=open(storage);
 await page2.ready({assistId:'new-session-a1a1'});
 assert.deepEqual(page2.relayCalls,[{enabled:true,segment:10}],'unconfirmed reload replays the cached segment');
 assert.equal(page2.stored().segment,10,'cached segment survives the same-session reload');
});

test('a segment Apply after a failed hints replay must not confirm the session (cached hints kept on reload)',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage,{hintsError:rateLimited()});
 await page.ready({assistId:'new-session-b2b2'});
 assert.deepEqual(page.hintCalls,[true],'hints replay attempted exactly once (no retry on 429)');
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'segment replay still succeeded');
 assert.equal(page.stored().confirmedAssistId,undefined,'partial restore must not confirm the session');
 page.get('segment-preset').value='15';
 await page.get('segment-apply').onclick();
 assert.equal(page.relayCalls.length,2,'segment Apply sent exactly one relaySettings');
 assert.deepEqual(page.relayCalls[1],{enabled:true,segment:15});
 assert.equal(page.stored().segment,15,'Apply still saves the segment preference');
 assert.equal(page.stored().confirmedAssistId,undefined,'segment Apply must not stamp confirmedAssistId');
 const page2=open(storage);
 await page2.ready({assistId:'new-session-b2b2'});
 assert.deepEqual(page2.hintCalls,[true],'unconfirmed reload replays the cached hints');
 assert.equal(page2.stored().hints,true,'cached hints survives the same-session reload');
 assert.deepEqual(page2.relayCalls,[{enabled:true,segment:15}],'cached segment is replayed too');
});

test('guard: a clean restore still confirms the session and a later hints tap keeps it',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage);
 await page.ready({assistId:'new-session-c3c3'});
 assert.deepEqual(page.hintCalls,[true]);
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}]);
 assert.equal(page.stored().confirmedAssistId,'new-session-c3c3','clean restore stamps confirmedAssistId');
 await page.get('hints').onclick();
 assert.deepEqual(page.hintCalls,[true,false]);
 assert.equal(page.stored().hints,false);
 assert.equal(page.stored().confirmedAssistId,'new-session-c3c3','a later hints tap must not un-confirm the session');
});
