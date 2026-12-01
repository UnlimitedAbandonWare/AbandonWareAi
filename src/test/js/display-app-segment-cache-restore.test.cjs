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

// Fake relay mirrors the server rule (DisplayRelay.java): segment must be 0 or an integer 5..60,
// otherwise the server answers 400 invalid_segment_seconds.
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
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});
   if(!(segment===0||(Number.isInteger(segment)&&segment>=5&&segment<=60)))throw Error('invalid_segment_seconds');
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

// app.js: a cached settings.segment the server rejects (e.g. 3) still passed the restore check and was
// replayed into every new session -> relaySettings(3) -> 400 invalid_segment_seconds -> generic error,
// confirmedAssistId skipped, so the replay+error repeated on every reload.
test('cached segment 3 (server-invalid) is dropped at load: no relay replay, no error, session still confirmed',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:3}));
 const page=open(storage);
 await page.ready({assistId:'new-session-aaaa'});
 assert.deepEqual(page.relayCalls,[],'server-invalid cached segment must not be replayed into a new session');
 assert.equal(page.get('error').textContent,'','a dropped cache entry must not surface an error');
 assert.equal(page.stored().confirmedAssistId,'new-session-aaaa','new session must still be confirmed');
 assert.deepEqual(page.hintCalls,[true],'cached hints restore is unaffected');
 assert.equal('segment' in page.stored(),false,'invalid cached segment stays deleted');
});

test('other server-invalid cached segments (2.5, 61, -1, "10") are dropped the same way',async()=>{
 for(const segment of [2.5,61,-1,'10']){
  const storage=memoryStorage();
  storage.setItem(KEY,JSON.stringify({segment}));
  const page=open(storage);
  assert.equal(page.get('segment-preset').value,'','no load hydrate for cached segment '+JSON.stringify(segment));
  await page.ready();
  assert.deepEqual(page.relayCalls,[],'no relay replay for cached segment '+JSON.stringify(segment));
  assert.equal(page.get('error').textContent,'','no error for cached segment '+JSON.stringify(segment));
 }
});

test('valid cached segments still work: 10 replays, 0 equals relay default, 15 hydrates the preset',async()=>{
 {const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({segment:10}));
  const page=open(storage);await page.ready();
  assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'cached 10 must be replayed into a new session');}
 {const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({segment:0}));
  const page=open(storage);await page.ready();
  assert.deepEqual(page.relayCalls,[],'cached 0 equals the relay default 0, so no replay is expected');}
 {const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({segment:15}));
  const page=open(storage);
  assert.equal(page.get('segment-preset').value,'15','cached 15 must hydrate the segment-preset select at load');
  await page.ready();
  assert.deepEqual(page.relayCalls,[{enabled:true,segment:15}],'cached 15 must be replayed into a new session');}
});
