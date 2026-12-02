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

function open(storage,{search='?mode=phone-test',lensReply,navigator:nav}={}){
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
  navigator:nav||{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}
function deferred(){let resolve,reject;const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});return {promise,resolve,reject};}

// app.js copy-lens is a purely local action (navigator.clipboard): it must never reach the
// server-facing act() busy gate, and its failures must not surface as 'check connection'
// request_failed — nothing network-related failed (R1 S31 denied.notConnectionMessage /
// noApi.notConnectionMessage / copyPending.noticeNotSaveSpecific / copyPending.applyNotDropped).
test('copy-lens: denied clipboard permission shows the clipboard notice, not a connection error',async()=>{
 const page=open(memoryStorage(),{navigator:{clipboard:{writeText:async()=>{const e=new Error('Write permission denied.');e.name='NotAllowedError';throw e;}}}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('lens-address').value='https://example.test/meta/index.html#view='+'a'.repeat(64);
 await page.get('copy-lens').onclick();
 await flush();
 const err=page.get('error').textContent;
 assert.match(err,/clipboard_unavailable/,'the shown code must be clipboard_unavailable');
 assert.match(err,/복사하지 못/,'the wearer gets the clipboard message');
 assert.doesNotMatch(err,/연결 상태를 확인/,'a local clipboard failure is not a connection problem');
 assert.doesNotMatch(page.get('lens-link-note').textContent,/복사했습니다/,'a failed copy must not claim success');
});

test('copy-lens: missing clipboard API shows the same clipboard notice',async()=>{
 const page=open(memoryStorage(),{navigator:{}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('lens-address').value='https://example.test/meta/index.html#view='+'b'.repeat(64);
 await page.get('copy-lens').onclick();
 await flush();
 const err=page.get('error').textContent;
 assert.match(err,/clipboard_unavailable/,'navigator.clipboard undefined must map to the same code');
 assert.match(err,/복사하지 못/);
 assert.doesNotMatch(err,/연결 상태를 확인/);
 assert.doesNotMatch(page.get('lens-link-note').textContent,/복사했습니다/);
});

test('copy-lens: a pending copy does not hold the busy gate — a lens Apply still posts',async()=>{
 const gate=deferred();
 const page=open(memoryStorage(),{navigator:{clipboard:{writeText:async()=>{await gate.promise;}}}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('lens-address').value='https://example.test/meta/index.html#view='+'c'.repeat(64);
 const pending=page.get('copy-lens').onclick();
 await flush();
 page.get('ld-cap-lines').value='7';page.get('ld-cap-lines').dispatchEvent({type:'input'});
 await page.get('ld-apply').onclick();
 await flush();
 assert.equal(page.lensCalls.length,1,'a pending local copy must not drop a lens Apply');
 assert.doesNotMatch(page.get('error').textContent,/저장 중/,'no save was running, so no saving notice');
 gate.resolve();await pending;await flush();
 assert.match(page.get('lens-link-note').textContent,/복사했습니다/,'the copy completes once released');
});

// Guard: the success path is unchanged — address copied, copied note shown, no error.
test('copy-lens: a successful copy shows the copied note and leaves #error empty',async()=>{
 let written=null;
 const page=open(memoryStorage(),{navigator:{clipboard:{writeText:async text=>{written=text;}}}});
 await page.ready({testStatus:status(LENS_V1,1)});
 const address='https://example.test/meta/index.html#view='+'d'.repeat(64);
 page.get('lens-address').value=address;
 await page.get('copy-lens').onclick();
 await flush();
 assert.equal(written,address,'writeText receives the lens address');
 assert.match(page.get('lens-link-note').textContent,/복사했습니다/);
 assert.equal(page.get('error').textContent,'');
});
