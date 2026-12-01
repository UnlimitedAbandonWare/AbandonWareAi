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
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

// app.js:89 load cleanup: a cached settings.lensDisplay that is not a plain object (string/array/
// scalar/null) must be dropped before the save sites merge {...(settings.lensDisplay||{}),...echo} —
// spreading a string/array leaks numeric-index keys into the stored lensDisplay.
test('non-object lensDisplay caches are discarded at load; font-reset stores only the server echo',async()=>{
 const echo={hintFontPx:26,preset:'STANDARD',hintQuietMs:2500};
 for(const seed of ['abc',[1,2],7,null]){
  const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
  const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:{...echo}}})});
  await page.ready();
  await page.get('ld-hint-font-reset').onclick();
  const ld=page.stored().lensDisplay;
  assert.equal(ld&&typeof ld==='object'&&!Array.isArray(ld),true,'stored lensDisplay must be a plain object (seed '+JSON.stringify(seed)+')');
  assert.equal(Object.keys(ld).some(k=>/^\d+$/.test(k)),false,'numeric-index keys must not leak into stored lensDisplay (seed '+JSON.stringify(seed)+')');
  assert.equal(ld.hintFontPx,26,'server echo keys must be stored (seed '+JSON.stringify(seed)+')');
  assert.equal(ld.preset,'STANDARD');
  assert.equal(ld.hintQuietMs,2500);
 }
});

test('a valid stored lensDisplay object survives the load guard and still merges on font-reset',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({lensDisplay:{preset:'DENSE',hintFontPx:30}}));
 const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:{hintFontPx:26}}})});
 await page.ready();
 await page.get('ld-hint-font-reset').onclick();
 const ld=page.stored().lensDisplay;
 assert.equal(ld.preset,'DENSE','cached fields the echo omits must be kept by the merge');
 assert.equal(ld.hintFontPx,26,'echo fields must override cached fields');
});
