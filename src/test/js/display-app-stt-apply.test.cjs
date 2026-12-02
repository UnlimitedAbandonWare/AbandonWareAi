const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const KEY='awx.display.settings.live';
const LENS_V1={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};
const status=(lensDisplay,version)=>({relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensDisplay,lensSettingsScope:'owner:fixture',lensSettingsVersion:version});
const SONIOX={engine:'soniox',fallbackAllowed:true,allowedFallbacks:['deepgram']};
const DEEPGRAM={engine:'deepgram',fallbackAllowed:true,allowedFallbacks:['soniox']};
const SONIOX_ONLY={engine:'soniox',fallbackAllowed:false,allowedFallbacks:[]};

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
 const nodes=new Map(),lensCalls=[],handlers={};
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
  addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

// app.js stt-apply: while connected the POST is authoritative — a rejected apply must not
// overwrite the locally cached sttPolicy that capture still uses (S16 conflict case).
test('409 lens_settings_conflict on stt-apply keeps the stored sttPolicy',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:SONIOX}));
 const page=open(storage,{lensReply:()=>{throw Object.assign(Error('lens_settings_conflict'),{status:409});}});
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},2)});
 page.get('stt-engine').value='local';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,1,'the apply still reaches the server first');
 // S19 (2026-10-17): ready() adopts the valid newer server echo DEEPGRAM as the accepted policy; the rejected 'local' apply must not replace it.
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'a rejected apply must not replace the accepted (server-adopted) policy');
 assert.match(page.get('error').textContent,/코드: lens_settings_conflict/);
 assert.equal(page.get('stt-status').textContent,'','no success text on a rejected apply');
});

// S16 offline case: connected session but the post itself fails — cache must stay untouched.
test('TypeError Failed to fetch on stt-apply keeps the stored sttPolicy',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({sttPolicy:DEEPGRAM}));
 const page=open(storage,{lensReply:()=>{throw new TypeError('Failed to fetch');}});
 await page.ready({testStatus:status({...LENS_V1,sttPolicy:DEEPGRAM},1)});
 page.get('stt-engine').value='soniox';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,1);
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'an offline apply must not replace the accepted policy');
 assert.match(page.get('error').textContent,/코드: request_failed/);
 assert.equal(page.get('stt-status').textContent,'');
});

// On success the cache commits only what the server accepted: the echo when it carries a
// valid sttPolicy (or null), otherwise the requested policy.
test('stt-apply stores the server echo, or the request when echo omits sttPolicy',async()=>{
 let page=open(memoryStorage(),{lensReply:()=>({testStatus:{lensDisplay:{...LENS_V1,sttPolicy:DEEPGRAM}}})});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('stt-engine').value='soniox';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,1);
 assert.deepEqual(page.stored().sttPolicy,DEEPGRAM,'cache must mirror the server echo, not the request');
 assert.match(page.get('stt-status').textContent,/저장했습니다/);

 page=open(memoryStorage(),{lensReply:()=>({testStatus:{lensDisplay:{...LENS_V1}}})});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('stt-engine').value='soniox';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,1);
 assert.deepEqual(page.stored().sttPolicy,SONIOX_ONLY,'no sttPolicy key in the echo keeps the requested policy');
});

// Not-ready contract (S22): with no connection there is no server authority — the apply
// posts nothing, writes nothing locally, and never claims 'saved'. The wearer retries
// after connecting; a local-only 'saved' used to be silently replaced by the ready echo.
test('stt-apply before ready posts nothing and never claims saved',async()=>{
 const page=open(memoryStorage());
 page.get('stt-engine').value='deepgram';page.get('stt-engine').onchange();
 await page.get('stt-apply').onclick();
 assert.equal(page.lensCalls.length,0,'no post while disconnected');
 assert.equal(page.stored().sttPolicy,undefined,'no local-only write while not ready');
 assert.doesNotMatch(page.get('stt-status').textContent,/저장했습니다/,'no saved claim before ready');
});
