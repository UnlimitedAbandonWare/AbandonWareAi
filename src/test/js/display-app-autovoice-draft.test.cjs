const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
// S20 regression guard for Codex's verified fix: fillAutoVoice (app.js:37-55) keeps a
// field whose draft differs from the last hydrated snapshot, so an unsaved auto-voice
// edit survives a server autoVoiceSettings echo. DISPLAY_APP_PATH points at a preimage
// (e.g. app.js.bak-20261017-2124, full rebuild on every echo) for the RED proof.
const APP=process.env.DISPLAY_APP_PATH?path.resolve(process.env.DISPLAY_APP_PATH):path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const AV_DEFAULTS={modeEnabled:false,hintsEnabled:true,phrases:[],language:'ko',hintLines:3,hintChars:200,preset:'general'}; // LensDisplayPrefs AutoVoiceTrigger.defaults
const INITIAL={...AV_DEFAULTS,hintLines:5,hintChars:400,phrases:[{id:'saved-1',language:'ko',text:'saved phrase one'}]};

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

function open(storage){
 const nodes=new Map(),calls=[];
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 let change=()=>{};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,audioAvailable:true,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensSettingsScope:'owner:fixture',lensSettingsVersion:1}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},hints:async()=>{},relaySettings:async()=>{},
  // fake server: applies autoVoiceTrigger patches (partial merge; restoreDefaults -> defaults) then echoes state back
  lensSettings:async(patch,reset)=>{calls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   const av=patch?.autoVoiceTrigger;
   if(av)client.state.autoVoiceSettings=av.restoreDefaults?JSON.parse(JSON.stringify(AV_DEFAULTS)):JSON.parse(JSON.stringify({...(client.state.autoVoiceSettings||{}),...av}));
   change(client.state);
   return {testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},
  NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html?mode=phone-test',search:'?mode=phone-test'},
  addEventListener(){}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,calls,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1,audioAvailable:true,role:'STANDALONE',
    autoVoiceSettings:JSON.parse(JSON.stringify(INITIAL)),autoVoiceRuntime:{state:'DISARMED'}},patch);change(client.state);await flush();await flush();},
  // a live server echo from another device: merge into autoVoiceSettings without any post
  async pushAv(patch={}){client.state.autoVoiceSettings={...(client.state.autoVoiceSettings||{}),...JSON.parse(JSON.stringify(patch))};change(client.state);await flush();await flush();}};
}
const texts=page=>page.get('av-phrases').children.map(row=>row.querySelector('input').value);

// S20 case 1: the wearer typed an unsaved phrase draft; a hints-only echo (another
// device's av-hints one-field save, app.js:259) must not wipe it.
test('an unsaved phrase draft survives a hints-only server echo',async()=>{
 const page=open(memoryStorage());
 await page.ready();
 assert.deepEqual(texts(page),['saved phrase one']);
 page.get('av-phrases').children[0].querySelector('input').value='unsaved draft';
 page.get('av-hints').checked=false;
 await page.get('av-hints').onchange();await flush();
 assert.equal(page.calls.length,1);
 assert.deepEqual(page.calls[0].patch,{autoVoiceTrigger:{hintsEnabled:false}},'the toggle posts a hints-only patch');
 assert.equal(page.client.state.autoVoiceSettings.hintsEnabled,false,'the one-field save reached the server state');
 assert.deepEqual(texts(page),['unsaved draft'],'an unrelated echo must not wipe the typed draft');
});

// S20 case 2: an untouched adjacent field (hintLines 5 -> 7) follows the newer echo
// while the unsaved phrase draft stays.
test('an untouched adjacent field follows the echo while the draft stays',async()=>{
 const page=open(memoryStorage());
 await page.ready();
 page.get('av-phrases').children[0].querySelector('input').value='unsaved draft';
 await page.pushAv({hintLines:7});
 assert.equal(page.get('av-lines').value,'7','the untouched hintLines field adopts the newer server value');
 assert.deepEqual(texts(page),['unsaved draft'],'the edited phrase field keeps the unsaved draft');
 assert.equal(page.calls.length,0,'a server echo never re-posts settings');
});

// S20 case 3: an explicit av-save posts the draft; the submitted snapshot is
// acknowledged, so the next echo hydrates every field normally.
test('an explicit save posts the draft and the next echo hydrates normally',async()=>{
 const page=open(memoryStorage());
 await page.ready();
 page.get('av-phrases').children[0].querySelector('input').value='unsaved draft';
 await page.get('av-save').onclick();await flush();
 assert.equal(page.calls.length,1,'the save posts once');
 const saved=page.calls[0].patch?.autoVoiceTrigger;
 assert.equal(saved?.phrases?.[0]?.text,'unsaved draft','the submitted snapshot carries the typed draft');
 assert.deepEqual(texts(page),['unsaved draft']);
 await page.pushAv({hintChars:300,phrases:[{id:'saved-2',language:'ko',text:'server phrase two'}]});
 assert.equal(page.get('av-chars').value,'300');
 assert.deepEqual(texts(page),['server phrase two'],'the acknowledged draft no longer blocks hydration');
});

// S20 case 4: an explicit av-reset is an acknowledged discard — it restores defaults
// and clears the draft state, so the next echo hydrates like a fresh page.
test('an explicit reset restores defaults and clears the draft state',async()=>{
 const page=open(memoryStorage());
 await page.ready();
 page.get('av-phrases').children[0].querySelector('input').value='pre-reset draft';
 await page.get('av-reset').onclick();await flush();
 assert.equal(page.calls[0].patch?.autoVoiceTrigger?.restoreDefaults,true,'reset posts restoreDefaults');
 assert.deepEqual(texts(page),[],'defaults carry no saved phrases');
 assert.equal(page.get('av-lines').value,String(AV_DEFAULTS.hintLines));
 assert.equal(page.get('av-chars').value,String(AV_DEFAULTS.hintChars));
 assert.equal(page.get('av-hints').checked,AV_DEFAULTS.hintsEnabled);
 await page.pushAv({phrases:[{id:'saved-3',language:'ko',text:'server phrase three'}],hintLines:6});
 assert.deepEqual(texts(page),['server phrase three'],'echoes hydrate normally after the reset');
 assert.equal(page.get('av-lines').value,'6');
});
