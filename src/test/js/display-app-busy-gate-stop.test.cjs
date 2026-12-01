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

function open(storage,{search='?mode=phone-test',lensReply,focusClose}={}){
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
 const capture={state:{phase:'OFF'},_active:false,stopCalls:0,finishCalls:0,startCalls:0,
  isActive(){return this._active;},activate(){this._active=true;this.state.phase='LISTENING';},
  async start(){this.startCalls++;this.activate();return true;},
  async stop(){this.stopCalls++;this._active=false;this.state.phase='OFF';this.notify?.();},
  async finish(){this.finishCalls++;this._active=false;this.state.phase='FINISHING';this.notify?.();await Promise.resolve();this.state.phase='OFF';this.notify?.();},
  reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 let change=()=>{};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture(opts){capture.notify=()=>opts.onChange(capture.state);return capture;}},
  NovaFocusControls:{mount:()=>({update(){},active:()=>!!focusClose,close:async()=>{if(focusClose)await focusClose();}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,audioAvailable:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}
function deferred(){let resolve,reject;const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});return {promise,resolve,reject};}


// Local fake-DOM seam from display-app-busy-feedback.test.cjs. Capture methods
// record immediate app dispatch; real media/late-response guards have their own tests.
const edit=(p,id,value)=>{p.get(id).value=value;p.get(id).dispatchEvent({type:'input'});};
async function saving(options={}){
 const gate=deferred();
 const page=open(memoryStorage(),{...options,lensReply:async()=>{await gate.promise;return {testStatus:{lensDisplay:{...LENS_V1,transcriptFontPx:30}}};}});
 await page.ready({testStatus:status(LENS_V1,1)});page.capture.activate();
 edit(page,'ld-cap-font','30');const pending=page.get('ld-apply').onclick();await flush();
 assert.equal(page.lensCalls.length,1,'save is already pending');
 return {page,gate,pending};
}
for(const control of ['stop','finish']){
 test(`${control} interrupts capture before a pending save settles and keeps the save gate`,async()=>{
  const {page,gate,pending}=await saving();edit(page,'hc-chars','500');
  const stopping=page.get(control).onclick();
  assert.equal(page.capture.isActive(),false,'capture must stop in this turn, before save release');
  assert.equal(page.capture[control==='stop'?'stopCalls':'finishCalls'],1);
  await page.get('hc-apply').onclick();
  assert.equal(page.lensCalls.length,1,'Stop must not unlock or replay another settings save');
  assert.equal(page.get('hc-chars').value,'500','unsent draft survives Stop');
  await stopping;assert.equal(page.capture.isActive(),false);
  gate.resolve();await pending;await flush();
  assert.equal(page.stored().lensDisplay.transcriptFontPx,30,'original save still commits');
  assert.equal(page.capture.isActive(),false,'late successful save cannot restart capture');
  assert.equal(page.get('hc-chars').value,'500');
 });
 test(`${control} cancels a manual start waiting behind a claim while a save is busy`,async()=>{
  const {page,gate,pending}=await saving();page.capture._active=false;
  const claim=deferred();page.client.reconnect=async()=>{await claim.promise;};
  page.get('microphone').onclick();await flush();
  assert.equal(page.get('microphone').disabled,true,'manual claim has not completed');
  await page.get(control).onclick();
  assert.equal(page.capture[control==='stop'?'stopCalls':'finishCalls'],1,'pending work cannot swallow Stop');
  claim.resolve();await flush();await flush();gate.resolve();await pending;await flush();
  assert.equal(page.capture.startCalls,0,'late claim must not call voice.start');
  assert.equal(page.capture.isActive(),false);assert.equal(page.get('microphone').disabled,false);
 });
}
test('Stop stops capture before awaiting a pending Focus close',async()=>{
 const close=deferred(),{page,gate,pending}=await saving({focusClose:()=>close.promise});
 const stopping=page.get('stop').onclick();
 assert.equal(page.capture.isActive(),false,'Focus close latency must not keep the mic on');
 assert.equal(page.capture.stopCalls,1);
 close.resolve();await stopping;gate.resolve();await pending;
 assert.equal(page.capture.isActive(),false);
});
test('rejected save keeps its draft and does not undo an immediate Stop',async()=>{
 const {page,gate,pending}=await saving();edit(page,'ld-cap-font','32');
 await page.get('stop').onclick();assert.equal(page.capture.isActive(),false);
 gate.reject(Object.assign(Error('settings_version_conflict'),{status:409}));await pending;await flush();
 assert.equal(page.capture.stopCalls,1);assert.equal(page.capture.isActive(),false);
 assert.equal(page.lensCalls.length,1);assert.equal(page.get('ld-cap-font').value,'32');
 assert.ok(page.get('error').textContent,'save rejection stays visible');
});
test('Stop also works during pairing without opening the ordinary busy gate',async()=>{
 const page=open(memoryStorage());await page.ready();page.capture.activate();
 const pair=deferred();let pairs=0;page.client.pairingCode=async()=>{pairs++;await pair.promise;return {code:'000000',validForMs:120000};};
 const pending=page.get('pair').onclick();await flush();
 await page.get('stop').onclick();assert.equal(page.capture.isActive(),false);
 await page.get('pair').onclick();assert.equal(pairs,1,'pairing remains serialized');
 pair.resolve();await pending;assert.equal(page.capture.isActive(),false);
});
