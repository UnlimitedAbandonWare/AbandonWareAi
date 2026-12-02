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

// app.js:231-234 — new-session cache restore replays hints then segment in ONE await chain: a transient
// hints failure (e.g. 429 display_rate_limited) aborts the chain, so the cached segment is skipped for the
// whole session (settingsApplied :224 is one-shot) even though the segment replay itself would succeed.
function open(storage,{search='?mode=phone-test',lensReply,hintsError,relayError,backgroundError}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],backgroundCalls=[],handlers={};let savedContext='기존 합성 배경';
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async text=>{backgroundCalls.push(text);if(backgroundError)throw backgroundError;savedContext=text;},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{hintCalls.push(e);if(hintsError)throw hintsError;client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});
   if(!(segment===0||(Number.isInteger(segment)&&segment>=5&&segment<=60)))throw Error('invalid_segment_seconds');
   if(relayError)throw relayError;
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
 return {get,client,capture,hintCalls,relayCalls,lensCalls,backgroundCalls,handlers,context:()=>savedContext,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}
const rateLimited=()=>Object.assign(Error('display_rate_limited'),{status:429});


const OLD='기존 합성 배경',OLD_STATUS='기존 합성 배경 준비됨';
const file=(bytes,name='same.txt',extra={})=>({name,size:bytes.length,arrayBuffer:async()=>Uint8Array.from(bytes).buffer,...extra});
async function page(options){const p=open(memoryStorage(),options);await p.ready();p.get('context-status').textContent=OLD_STATUS;return p;}
async function pick(p,f){p.get('context-file').files=[f];p.get('context-file').value='C:/fakepath/'+f.name;await p.get('context-file').onchange();await flush();}
for(const [name,f] of [
 ['CP949',file([0xb0,0xa1])],['UTF16',file([0xff,0xfe,0x00,0xac])],
 ['extension',file(Buffer.from('synthetic'),'same.md')],['byte limit',file([65],'same.txt',{size:32001})],
 ['character limit',file(Buffer.from('가'.repeat(8001)))]] ){
 test(`invalid ${name} shows the UTF-8 TXT contract, resets selection and preserves context`,async()=>{
  const p=await page();await pick(p,f);
  assert.match(p.get('error').textContent,/UTF-8 TXT/);assert.doesNotMatch(p.get('error').textContent,/연결 상태/);
  assert.equal(p.get('context-file').value,'');assert.deepEqual(p.backgroundCalls,[]);
  assert.equal(p.context(),OLD);assert.equal(p.get('context-status').textContent,OLD_STATUS);
 });
}
test('local File read failure has a local error and keeps the accepted context',async()=>{
 const p=await page();await pick(p,file([65],'same.txt',{arrayBuffer:async()=>{throw Error('unreadable fixture');}}));
 assert.match(p.get('error').textContent,/파일을 읽지 못했습니다/);assert.doesNotMatch(p.get('error').textContent,/연결 상태/);
 assert.equal(p.get('context-file').value,'');assert.equal(p.context(),OLD);assert.deepEqual(p.backgroundCalls,[]);
 assert.equal(p.get('context-status').textContent,OLD_STATUS);
});
test('supported UTF-8 TXT loads once and keeps its success status',async()=>{
 const p=await page(),text='합성 새 배경';await pick(p,file(Buffer.from(text)));
 assert.deepEqual(p.backgroundCalls,[text]);assert.equal(p.context(),text);
 assert.match(p.get('context-status').textContent,/배경 TXT 준비됨/);assert.equal(p.get('context-file').value,'');assert.equal(p.get('error').textContent,'');
});
test('after an invalid pick the same filename corrected to UTF-8 can be selected',async()=>{
 const p=await page();await pick(p,file([0xb0,0xa1]));
 assert.equal(p.get('context-file').value,'','clear the native input so a same-path pick can fire change');
 assert.equal(p.context(),OLD);assert.deepEqual(p.backgroundCalls,[]);
 const corrected='같은 파일의 합성 수정 내용';await pick(p,file(Buffer.from(corrected)));
 assert.deepEqual(p.backgroundCalls,[corrected]);assert.equal(p.context(),corrected);assert.equal(p.get('error').textContent,'');
});
test('a background transport error keeps its own code and is not mislabeled as encoding',async()=>{
 const p=await page({backgroundError:rateLimited()});await pick(p,file(Buffer.from('합성 전송 실패')));
 assert.match(p.get('error').textContent,/display_rate_limited/);assert.doesNotMatch(p.get('error').textContent,/context_limit|context_file_unreadable/);
 assert.equal(p.get('context-file').value,'');assert.equal(p.backgroundCalls.length,1);assert.equal(p.context(),OLD);
 assert.equal(p.get('context-status').textContent,OLD_STATUS);
});
test('a pick rejected during a save resets selection without reading or replaying it',async()=>{
 const p=await page();let release,reads=0,hints=0,finishes=0;
 const gate=new Promise(resolve=>{release=resolve;});
 p.client.hints=async()=>{hints++;await gate;};
 p.capture.finish=async()=>{finishes++;};
 const pending=p.get('hints').onclick();await flush();
 const text='같은 파일의 합성 배경',f=file(Buffer.from(text),'same.txt',{
  arrayBuffer:async()=>{reads++;return Uint8Array.from(Buffer.from(text)).buffer;}});
 await pick(p,f);
 assert.equal(p.get('context-file').value,'','busy rejection must allow the same path to fire change later');
 assert.equal(reads,0);assert.equal(finishes,0);assert.deepEqual(p.backgroundCalls,[]);
 assert.equal(p.context(),OLD);assert.equal(p.get('context-status').textContent,OLD_STATUS);
 assert.ok(p.get('error').textContent,'busy rejection remains visible');
 await p.get('hints').onclick();assert.equal(hints,1,'file rejection must not release the save gate');
 release();await pending;await flush();assert.equal(reads,0,'no queued file replay');
 await pick(p,f);assert.equal(reads,1);assert.deepEqual(p.backgroundCalls,[text]);
 assert.equal(p.context(),text);assert.equal(p.get('context-file').value,'');
});
