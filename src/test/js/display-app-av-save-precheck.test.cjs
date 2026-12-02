const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP='C:/AbandonWare/demo-1/demo-1/src/main/resources/static/assets/display/app.js';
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
  querySelector(sel){return this.children.find(c=>c.tagName===String(sel).toUpperCase())||null;},getClientRects:()=>[]};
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
function deferred(){let resolve,reject;const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});return {promise,resolve,reject};}
const phraseRow=(language,text)=>({dataset:{phraseId:'p-'+language},querySelector:q=>({value:q==='select'?language:text})});


// C3 (promoted from data/agent-handoff/devin-display-settings-contract-red-f6a7b8c9/red/, 2026-10-18)
// av-save must pre-block a payload the server must reject: mode on + zero
// phrases for the selected language -> LensDisplayPrefs.java:232 400.
// Same condition as av-prepare (app.js:324); error text comes from the
// existing auto_voice_phrases_required entry in errorMessages (app.js:67).
test('C3: av-save must pre-block mode-enable with zero phrases for the language',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1),
  autoVoiceSettings:{modeEnabled:false,hintsEnabled:true,phrases:[],language:'ko',hintLines:3,hintChars:200,preset:'general'}});
 page.get('av-mode').checked=true;
 page.get('av-language').value='ko';
 page.get('av-lines').value='3';
 page.get('av-chars').value='200';
 await page.get('av-save').onclick();
 assert.equal(page.lensCalls.length,0,'av-save must not POST a payload the server rejects (LensDisplayPrefs.java:232)');
 assert.match(page.get('error').textContent,/문구/,'expected the phrases-required guidance before posting');
});

test('C3-control: av-save with a phrase for the language saves normally',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1),
  autoVoiceSettings:{modeEnabled:false,hintsEnabled:true,phrases:[],language:'ko',hintLines:3,hintChars:200,preset:'general'}});
 page.get('av-mode').checked=true;
 page.get('av-language').value='ko';
 page.get('av-lines').value='3';
 page.get('av-chars').value='200';
 page.get('av-phrases').children.push(phraseRow('ko','노바'));
 await page.get('av-save').onclick();
 assert.equal(page.lensCalls.length,1,'av-save with a matching phrase must still POST');
 assert.equal(page.lensCalls[0].patch?.autoVoiceTrigger?.modeEnabled,true);
 assert.equal(page.lensCalls[0].patch?.autoVoiceTrigger?.phrases?.[0]?.language,'ko');
});

test('C3-lang: av-save pre-blocks language switch with no phrase for the new language',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:status(LENS_V1,1),
  autoVoiceSettings:{modeEnabled:true,hintsEnabled:true,phrases:[{id:'saved-1',language:'ko',text:'노바'}],language:'ko',hintLines:5,hintChars:400,preset:'general'}});
 page.get('av-mode').checked=true;
 page.get('av-language').value='en';
 page.get('av-lines').value='5';
 page.get('av-chars').value='400';
 await page.get('av-save').onclick();
 assert.equal(page.lensCalls.length,0,'a ko-only phrase list cannot satisfy language=en (server: phrases_required)');
 assert.match(page.get('error').textContent,/문구/,'expected the phrases-required guidance before posting');
});
