const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const KEY='awx.display.settings.live';
const LENS_V1={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};
const status=(lensDisplay,version)=>({relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensDisplay,lensSettingsScope:'owner:fixture',lensSettingsVersion:version});
const SONIOX={engine:'soniox',fallbackAllowed:true,allowedFallbacks:['deepgram']};
const DEEPGRAM={engine:'deepgram',fallbackAllowed:true,allowedFallbacks:['soniox']};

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

// N4b (judge APPLY 2026-10-18): after a valid server sttPolicy was seen on the same assist,
// an explicit server null (LensDisplayPrefs.java pickSttPolicy: explicit JSON null clears)
// must clear this device's capture cache and hydrate the control to unset.
test('C2: an explicit null server sttPolicy after a seen valid policy clears cache and control',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 await page.push({testStatus:status({...LENS_V1,sttPolicy:null},3)});
 const cacheAfterNull=page.stored().sttPolicy,engineAfterNull=page.get('stt-engine').value;
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},4)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'a later valid echo still adopts');
 assert.equal(cacheAfterNull,undefined,'owner null-clear must reach the capture cache');
 assert.equal(engineAfterNull,'','the stt-engine control must show the cleared policy');
});

// Guard: a never-seen explicit null still means "never set" — the local cache survives.
// (First-null-after-reload semantics stay unresolved without server metadata, per judge.)
test('a first explicit null before any seen valid policy keeps the local cache',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:null},2)});
 await page.push({testStatus:status({...LENS_V1,sttPolicy:null},3)});
 assert.deepEqual(page.stored().sttPolicy,SONIOX,'a never-seen null must not wipe the cache');
 assert.equal(page.get('stt-engine').value,'soniox','the control still shows the cached policy');
});

// Guard: a missing sttPolicy key is an absent field, not an explicit clear — never wipes.
test('a missing sttPolicy key after a seen valid policy keeps the local cache',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 const ld={...LENS_V1};delete ld.sttPolicy;
 await page.push({testStatus:status(ld,3)});
 assert.deepEqual(page.stored().sttPolicy,SONIOX,'an absent field must not wipe the cache');
});

// Dirty draft: the explicit clear reaches the capture cache, but the unapplied control
// draft stays — same preservation contract as a differing valid echo.
test('an explicit null clear keeps an unapplied stt draft in the controls',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 page.get('stt-engine').value='local';page.get('stt-engine').onchange();
 await page.push({testStatus:status({...LENS_V1,sttPolicy:null},3)});
 assert.equal(page.stored().sttPolicy,undefined,'the capture cache follows the owner clear');
 assert.equal(page.get('stt-engine').value,'local','the unapplied draft stays in the control');
 assert.match(page.get('stt-status').textContent,/다른 기기/,'stt-status notes the cross-device clear');
});

// Assist transition resets the seen state: the first echo on a new assist is a load, so an
// explicit null there cannot yet be told apart from never-set and must not clear.
test('an assist switch resets seen state so a first null on the new assist does not clear',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 await page.push({assistId:'fixture-assist-2',epoch:2,testStatus:status({...LENS_V1,sttPolicy:null},3)});
 assert.deepEqual(page.stored().sttPolicy,SONIOX,'a first null on a new assist must not clear the cache');
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},4)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'a valid echo on the new assist still adopts');
 await page.push({testStatus:status({...LENS_V1,sttPolicy:null},5)});
 assert.equal(page.stored().sttPolicy,undefined,'a null after seen-on-this-assist clears');
});
