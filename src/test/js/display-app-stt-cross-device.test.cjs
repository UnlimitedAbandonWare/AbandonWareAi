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

// S19 reopen case: the server echo is canonical across devices — a stale cached policy must
// be replaced by a different valid server policy on first hydration (device B saved deepgram).
test('server echo with a different valid sttPolicy replaces the stale cache',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},2)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'the cached soniox policy must adopt the server deepgram echo');
 assert.equal(page.get('stt-engine').value,'deepgram');
 assert.equal(page.get('stt-fallback').checked,true);
 assert.equal(page.get('stt-backup').value,'soniox');
 assert.deepEqual(page.lensCalls,[],'adopting a server echo must not re-post settings');
});

// S19 live push case: a newer lensSettingsVersion echo carries another device's policy —
// the newer-version branch must adopt STT the same way it rehydrates lens/context inputs.
test('a newer lensSettingsVersion echo adopts the server sttPolicy over the cache',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 assert.deepEqual(page.stored().sttPolicy,SONIOX);
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},3)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'a pushed echo must adopt the newer server policy');
 assert.equal(page.get('stt-engine').value,'deepgram');
 assert.deepEqual(page.lensCalls,[]);
});

// Guard: an unapplied control draft is the user's intent — a pushed echo must not clobber it.
// The capture cache is separate: settings.sttPolicy follows the owner server echo (S21).
test('an unapplied stt-engine draft survives a newer server echo',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 page.get('stt-engine').value='local';page.get('stt-engine').onchange();
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},3)});
 assert.equal(page.get('stt-engine').value,'local','an unapplied draft must not be overwritten');
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'the capture cache follows the server echo even while a draft is open');
 assert.match(page.get('stt-status').textContent,/다른 기기/,'stt-status notes the cross-device change');
 assert.deepEqual(page.lensCalls,[]);
});

// S21: the wearer edits the engine but never applies — the owner server echo must still
// reach the capture cache while the draft stays in the controls.
test('an unapplied draft keeps the control while the cache adopts the server echo',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 page.get('stt-engine').value='local';page.get('stt-engine').onchange();
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},3)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'capture cache must follow the owner server policy even while a draft is open');
 assert.equal(page.get('stt-engine').value,'local','the unapplied draft stays in the control');
 assert.match(page.get('stt-status').textContent,/다른 기기/,'stt-status notes the cross-device change');
 assert.deepEqual(page.lensCalls,[],'adopting a server echo must not re-post settings');
});

// S21: a 409-rejected apply leaves sttDirty set — the next server echo must still reach
// the capture cache while the rejected draft stays visible.
test('a rejected apply does not block the next server echo from the capture cache',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage,{lensReply:()=>{throw Object.assign(Error('lens_settings_conflict'),{status:409});}});
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 page.get('stt-engine').value='local';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,1,'the apply still reaches the server first');
 assert.deepEqual(page.stored().sttPolicy,SONIOX,'a rejected apply never writes the draft into the cache');
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},3)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'the capture cache follows the next server echo despite the rejected apply');
 assert.equal(page.get('stt-engine').value,'local','the rejected draft stays visible in the control');
});

// Guard: a null/absent server sttPolicy means "never set" — the offline local fallback survives.
test('a null server sttPolicy never wipes the cached local policy',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:null},2)});
 await page.push({testStatus:status({...LENS_V1,sttPolicy:null},3)});
 assert.deepEqual(page.stored().sttPolicy,SONIOX);
 assert.equal(page.get('stt-engine').value,'soniox');
});

// S22: pressing apply before the page is ready must not write anything — the button is
// disabled, and even a harness-level click posts nothing, caches nothing, and never claims
// 'saved'. The unapplied draft is kept (sttDirty stays true); the ready echo still adopts
// the owner server policy into the capture cache while the draft stays in the control.
test('stt-apply before ready never claims saved; the owner echo wins on ready',async()=>{
 const page=open(memoryStorage());
 assert.equal(page.get('stt-apply').disabled,true,'stt-apply is disabled while the page is not ready');
 page.get('stt-engine').value='soniox';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,0,'a pre-ready apply must not post');
 assert.equal(page.stored().sttPolicy,undefined,'a pre-ready apply must not write the local cache');
 assert.doesNotMatch(page.get('stt-status').textContent,/저장했습니다/,'no saved claim before ready');
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},2)});
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'the capture cache adopts the owner server policy');
 assert.equal(page.get('stt-engine').value,'soniox','the unapplied draft survives ready hydration (S21)');
 assert.match(page.get('stt-status').textContent,/서버의 전사 설정을 불러왔습니다/,'first ready hydration is a load, not a cross-device change');
 assert.doesNotMatch(page.get('stt-status').textContent,/다른 기기/,'no other device changed anything on first load');
 assert.equal(page.get('stt-apply').disabled,false,'stt-apply is enabled once ready and owned');
});

// S22: the disabled flag tracks readiness — blocked while PREPARING, usable once ready+owned.
test('stt-apply is disabled before ready and enabled once ready and owned',async()=>{
 const page=open(memoryStorage());
 assert.equal(page.get('stt-apply').disabled,true);
 await page.ready({testStatus:status(LENS_V1,1)});
 assert.equal(page.get('stt-apply').disabled,false);
});

// S22 non-draft path: with no pending edit the pre-ready apply is a no-op and the ready
// echo hydrates the control straight to the owner policy (brief case (a) end-state).
test('a pre-ready apply with no draft leaves the control to hydrate from the server echo',async()=>{
 const page=open(memoryStorage());
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,0);
 assert.equal(page.stored().sttPolicy,undefined);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},2)});
 assert.equal(page.get('stt-engine').value,'deepgram','with no draft the owner policy hydrates the control');
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM);
});

// A server echo identical to the open draft resolves the pending state: nothing changed
// elsewhere, so sttDirty clears with no cross-device/pending note, and the next differing
// echo hydrates the controls like any other owner update.
test('a server echo equal to the draft clears sttDirty with no pending note',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage);
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:SONIOX},2)});
 page.get('stt-engine').value='deepgram';page.get('stt-engine').onchange();
 page.get('stt-fallback').checked=false;page.get('stt-fallback').onchange();
 const DRAFT={engine:'deepgram',fallbackAllowed:false,allowedFallbacks:[]};
 await page.push({testStatus:status({...LENS_V1,sttPolicy:DRAFT},3)});
 assert.deepEqual(page.stored().sttPolicy,DRAFT,'the capture cache still follows the owner echo');
 assert.equal(page.get('stt-engine').value,'deepgram');
 assert.doesNotMatch(page.get('stt-status').textContent,/다른 기기|적용하지 않은 수정/,'an echo matching the draft shows no pending-change note');
 assert.deepEqual(page.lensCalls,[],'adopting a server echo must not re-post settings');
 await page.push({testStatus:status({...LENS_V1,sttPolicy:SONIOX},4)});
 assert.equal(page.get('stt-engine').value,'soniox','sttDirty cleared: a later differing echo hydrates the control');
 assert.deepEqual(page.stored().sttPolicy,SONIOX);
});
