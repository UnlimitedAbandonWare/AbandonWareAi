const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(process.env.DISPLAY_APP_PATH||path.join(__dirname,'../../../main/resources/static/assets/display/app.js'));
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

const type=(page,id,value)=>{const el=page.get(id);el.value=value;el.dispatchEvent({type:'input',target:el,bubbles:true});};
const integersOnly=patch=>Object.values(patch).every(v=>typeof v!=='number'||Number.isInteger(v));

// app.js:402-403 lensVal/lensRangeVal + :437-439 readContextPatch must stop non-integer and
// out-of-range numbers on the page (server rejects them with 400 since LensDisplayPrefs.Patch
// StrictInteger/StrictLong). Mirrors tools/display-r1-tester-20261017/r1-tester.cjs S25.
const INVALID_CASES=[
 ['ld-cap-lines','6.5','ld-apply'],['ld-hint-lines','-5','ld-apply'],['ld-hint-chars','3e2','ld-apply'],
 ['ld-cap-font','26.0','ld-apply'],['hc-chars','500.5','hc-apply'],['hc-tokens','','hc-apply'],
 ['hc-window','4','hc-apply'],['hc-chars','8193','hc-apply'],['hc-tokens','49','hc-apply'],
];
for(const [id,value,button] of INVALID_CASES){
 test('invalid '+id+'='+JSON.stringify(value)+' is blocked on the page, never posted',async()=>{
  const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
  const sent=page.lensCalls.length;
  type(page,id,value);page.get('error').textContent='';
  await page.get(button).onclick();await flush();
  assert.equal(page.lensCalls.length,sent,id+'='+JSON.stringify(value)+' must not reach lensSettings');
  const err=String(page.get('error').textContent||'');
  assert.ok(err.length>0,'the wearer must see a message');
  assert.match(err,/[0-9]/,'the message must name the valid range');
  assert.doesNotMatch(err,/다시 연결|연결 상태를 확인/,'the message must not be the reconnect fallback');
  assert.equal(page.get(id).value,value,'the typed draft stays in the field for correction');
  assert.equal(page.stored().lensDisplay,undefined,'a rejected input must not touch the local lens cache');
 });
}

test('valid context edges 0/8192/50 post exactly one all-integer patch',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 type(page,'hc-window','0');type(page,'hc-chars','8192');type(page,'hc-tokens','50');
 page.get('error').textContent='';await page.get('hc-apply').onclick();await flush();
 assert.equal(page.lensCalls.length,1,'valid edges must still reach the server');
 const patch=page.lensCalls[0].patch;
 assert.equal(patch.historyWindowMs,0);assert.equal(patch.historyMaxChars,8192);assert.equal(patch.historyMaxTokens,50);
 assert.ok(integersOnly(patch),'every numeric patch value must be an integer');
 assert.equal(String(page.get('error').textContent||''),'','valid edges raise no error');
});

test('valid lens edges post exactly one patch whose ms fields are seconds*1000 integers',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 type(page,'ld-cap-lines','8');type(page,'ld-hint-chars','240');
 page.get('error').textContent='';await page.get('ld-apply').onclick();await flush();
 assert.equal(page.lensCalls.length,1);
 const patch=page.lensCalls[0].patch;
 assert.equal(patch.transcriptMaxLines,8);assert.equal(patch.hintTargetChars,240);
 assert.equal(patch.transcriptTtlMs,20000);assert.equal(patch.hintTtlMs,20000);
 assert.equal(patch.autoPageMs,5000);assert.equal(patch.triggerQuietMs,2500);
 assert.equal(patch.cueCooldownMs,10000);assert.equal(patch.forceAfterMs,180000);
 assert.ok(integersOnly(patch),'ms fields must be seconds*1000 integers');
});
