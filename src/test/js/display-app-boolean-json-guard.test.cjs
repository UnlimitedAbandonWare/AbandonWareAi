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

const toggle=(page,id,checked)=>{const el=page.get(id);el.checked=checked;el.dispatchEvent({type:'change',target:el,bubbles:true});};

// app.js:434-435 readContextPatch reads .checked (real boolean) and app.js:260/:62 av-* paths do the
// same; the wire must carry JSON true/false because the server StrictBoolean-rejects 1/0/"true"/"false"
// (LensDisplayPrefs AutoVoicePatch :245/:248, Patch :269/:270 -> invalid_display_boolean).
test('hc-history toggle posts historyEnabled as a JSON boolean matching the checkbox',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 for(const checked of [false,true]){
  toggle(page,'hc-history',checked);await page.get('hc-apply').onclick();await flush();
  const patch=page.lensCalls.at(-1).patch;
  assert.equal(typeof patch.historyEnabled,'boolean','historyEnabled must be a JSON boolean, not 1/0 or "true"/"false"');
  assert.equal(patch.historyEnabled,checked,'historyEnabled must match the checkbox');
 }
 assert.equal(page.lensCalls.length,2);
});

test('hc-topic toggle posts topicResetEnabled as a JSON boolean matching the checkbox',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 for(const checked of [false,true]){
  toggle(page,'hc-topic',checked);await page.get('hc-apply').onclick();await flush();
  const patch=page.lensCalls.at(-1).patch;
  assert.equal(typeof patch.topicResetEnabled,'boolean','topicResetEnabled must be a JSON boolean, not 1/0 or "true"/"false"');
  assert.equal(patch.topicResetEnabled,checked,'topicResetEnabled must match the checkbox');
 }
 assert.equal(page.lensCalls.length,2);
});

test('av-hints and av-save post hintsEnabled/modeEnabled as JSON booleans',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 for(const checked of [true,false]){
  page.get('av-hints').checked=checked;await page.get('av-hints').onchange();
  const trig=page.lensCalls.at(-1).patch.autoVoiceTrigger;
  assert.equal(typeof trig.hintsEnabled,'boolean','av-hints hintsEnabled must be a JSON boolean');
  assert.equal(trig.hintsEnabled,checked,'av-hints hintsEnabled must match the checkbox');
 }
 const av={modeEnabled:true,hintsEnabled:false,language:'ko',preset:'FOCUS',phrases:[],hintLines:4,hintChars:200};
 await page.ready({testStatus:status(LENS_V1,2),autoVoiceSettings:av});
 page.get('av-hints').checked=true;
 // modeEnabled:true needs a matching-language phrase row or av-save throws auto_voice_phrases_required (LensDisplayPrefs :232)
 page.get('av-phrases').children.push({dataset:{phraseId:'p1'},querySelector:t=>({value:t==='select'?'ko':'노바'})});
 await page.get('av-save').onclick();await flush();
 const trig=page.lensCalls.at(-1).patch.autoVoiceTrigger;
 assert.equal(typeof trig.modeEnabled,'boolean','modeEnabled must be a JSON boolean');
 assert.equal(trig.modeEnabled,true);
 assert.equal(typeof trig.hintsEnabled,'boolean','hintsEnabled must be a JSON boolean');
 assert.equal(trig.hintsEnabled,true);
});

test('serialized patches carry JSON booleans only, never 1/0 or "true"/"false"',async()=>{
 const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
 toggle(page,'hc-history',false);toggle(page,'hc-topic',false);
 await page.get('hc-apply').onclick();await flush();
 page.get('av-hints').checked=true;await page.get('av-hints').onchange();
 assert.equal(page.lensCalls.length,2);
 const bad=/"(historyEnabled|topicResetEnabled|hintsEnabled|modeEnabled)":(1|0|"true"|"false")/;
 for(const call of page.lensCalls)assert.doesNotMatch(JSON.stringify(call.patch),bad);
 const [hc,av]=page.lensCalls;
 assert.match(JSON.stringify(hc.patch),/"historyEnabled":false/);
 assert.match(JSON.stringify(hc.patch),/"topicResetEnabled":false/);
 assert.match(JSON.stringify(av.patch),/"autoVoiceTrigger":\{"hintsEnabled":true\}/);
});
