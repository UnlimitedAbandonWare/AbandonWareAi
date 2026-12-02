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
 const capture={state:{phase:'OFF'},stopCalls:0,isActive:()=>false,start:async()=>true,stop(){capture.stopCalls++;},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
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
function deferred(){let resolve,reject;const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});return {promise,resolve,reject};}

// app.js act() : the shared busy notice must describe the in-flight work. While a pairing
// (pairingCode) act is pending, tapping ld-apply must not claim a save is running
// (R1 S27 applyDuringPair.noticeNotSaveSpecific).
test('ld-apply tap during a pending pairing act shows a busy notice that does not claim a save',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1)});
 const realPair=page.client.pairingCode,gate=deferred();
 page.client.pairingCode=async()=>{await gate.promise;return realPair();};
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
 const pending=page.get('pair').onclick();
 await flush();
 const tap=page.get('ld-apply').onclick();
 await flush();
 const err=page.get('error').textContent;
 assert.ok(err.length>0,'a busy tap must tell the wearer, not drop silently');
 assert.doesNotMatch(err,/저장/,'the notice must not claim a save while pairing is in flight');
 assert.equal(page.lensCalls.length,0,'the busy tap must not post lensSettings');
 gate.resolve();await pending;await tap;await flush();
 page.client.pairingCode=realPair;
});

// S26 regression guard: while a lens save is in flight, tapping another Apply still shows
// the save-specific busy notice and keeps the untapped draft.
test('other Apply tap during a pending save still shows the save busy notice and keeps the draft',async()=>{
 const gate=deferred();
 const page=open(memoryStorage(),{lensReply:async()=>{await gate.promise;return {testStatus:{lensDisplay:{...LENS_V1,transcriptFontPx:30}}};}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
 const pending=page.get('ld-apply').onclick();
 await flush();
 assert.equal(page.lensCalls.length,1,'ld-apply save is in flight');
 page.get('hc-chars').value='500';page.get('hc-chars').dispatchEvent({type:'input'});
 await page.get('hc-apply').onclick();
 const err=page.get('error').textContent;
 assert.ok(err.length>0,'a busy tap must show a non-empty notice');
 assert.match(err,/저장 중/,'during a real save the notice still says a save is running');
 assert.equal(page.lensCalls.length,1,'the busy tap must not post a second lensSettings');
 assert.equal(page.get('hc-chars').value,'500','the unsent draft stays in the field');
 gate.resolve();await pending;await flush();
});

// Codex stop-during-save: the stopCapture branch bypasses the busy gate entirely,
// so Stop while a save is pending still stops capture.
test('stop during a pending save still stops capture via the stopCapture branch',async()=>{
 const gate=deferred();
 const page=open(memoryStorage(),{lensReply:async()=>{await gate.promise;return {testStatus:{lensDisplay:{...LENS_V1,transcriptFontPx:30}}};}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
 const pending=page.get('ld-apply').onclick();
 await flush();
 assert.equal(page.lensCalls.length,1,'ld-apply save is in flight');
 await page.get('stop').onclick();
 assert.equal(page.capture.stopCalls,1,'Stop is never dropped by the shared busy gate');
 gate.resolve();await pending;await flush();
});
