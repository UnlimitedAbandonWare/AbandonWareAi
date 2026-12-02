const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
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
 const nodes=new Map(),lensCalls=[];
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},hints:async()=>{},relaySettings:async()=>{},
  lensSettings:async(patch,reset)=>{lensCalls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   return lensReply?lensReply({patch,reset},lensCalls.length):{testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 let change=()=>{};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},
  NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(){}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,lensCalls,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  async push(patch={}){Object.assign(client.state,patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

// N4-C5 cross-device soft-lock: the server accepts triggerQuietMs 500..30000
// (LensDisplayPrefs MIN/MAX), but the client only produces 1.0..30.0 s for
// ld-quiet. When another device or the API saves 500-999 ms, this device
// hydrates '0.5'..'0.9' into ld-quiet; the next Apply re-validates the
// unedited field and throws lens_seconds_range, blocking every save.
test('a hydrated sub-second triggerQuietMs does not soft-lock an unrelated Apply',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status({...LENS_V1,triggerQuietMs:700},2)});
 assert.equal(page.get('ld-quiet').value,'0.7','the server echo hydrates ld-quiet in seconds');
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').input();
 await page.get('ld-apply').onclick();
 assert.equal(page.lensCalls.length,1,'Apply must reach the server even with a hydrated 700 ms quiet value');
 assert.equal(page.lensCalls[0].patch.triggerQuietMs,700,'the untouched quiet value is resent within the server range');
 assert.equal(page.lensCalls[0].patch.transcriptFontPx,30,'the edited field is applied normally');
});

// Boundary: the user can also type the server minimum directly — 0.5 s = 500 ms
// is valid per LensDisplayPrefs.MIN_TRIGGER_QUIET_MS and must be accepted.
test('a typed 0.5 s ld-quiet is accepted as the server minimum 500 ms',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-quiet').value='0.5';page.get('ld-quiet').input();
 await page.get('ld-apply').onclick();
 assert.equal(page.lensCalls.length,1,'a 0.5 s edit must post');
 assert.equal(page.lensCalls[0].patch.triggerQuietMs,500,'0.5 s maps to the server minimum 500 ms');
});

// Guard: widening to the server range must not accept values below it —
// 0.4 s (400 ms) is still rejected before any post is attempted.
test('a typed 0.4 s ld-quiet is still rejected below the server minimum',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-quiet').value='0.4';page.get('ld-quiet').input();
 await page.get('ld-apply').onclick();
 assert.equal(page.lensCalls.length,0,'a sub-minimum edit must not post');
 assert.match(page.get('error').textContent,/lens_seconds_range/,'the range error is surfaced');
});
