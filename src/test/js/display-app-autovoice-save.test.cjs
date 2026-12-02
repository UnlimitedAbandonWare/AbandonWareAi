const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
// S16-style consistency guard: a rejected auto-voice save (409 CAS conflict / not-owner /
// offline) must leave the local presentation flag and the controls on the server truth,
// and read-only standalone devices must not offer auto-voice save controls at all.
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const INITIAL={modeEnabled:true,hintsEnabled:true,phrases:[{id:'saved-1',language:'ko',text:'saved phrase one'}],language:'ko',hintLines:5,hintChars:400,preset:'general'};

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

function open(storage,{eventOwner='THIS DEVICE',reject}={}){
 const nodes=new Map(),calls=[],presentationCalls=[];
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 let change=()=>{};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,audioAvailable:true,
   testStatus:{relay:{eventOwner,enabled:true,segmentSeconds:0},lensSettingsScope:'owner:fixture',lensSettingsVersion:1}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(enabled){presentationCalls.push(enabled);},
  pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},hints:async()=>{},relaySettings:async()=>{},
  // fake server: records the post; a queued rejection propagates without mutating server state
  lensSettings:async(patch,reset)=>{calls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   if(reject)throw reject({patch,reset},calls.length);
   const av=patch?.autoVoiceTrigger;
   if(av)client.state.autoVoiceSettings=JSON.parse(JSON.stringify({...(client.state.autoVoiceSettings||{}),...av}));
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
 return {get,client,calls,presentationCalls,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1,audioAvailable:true,role:'STANDALONE',
    autoVoiceSettings:JSON.parse(JSON.stringify(INITIAL)),autoVoiceRuntime:{state:'DISARMED'}},patch);change(client.state);await flush();await flush();},
  async push(patch={}){Object.assign(client.state,patch);change(client.state);await flush();await flush();}};
}
const reject409=()=>{throw Object.assign(Error('lens_settings_conflict'),{status:409});};

// A 409-rejected one-field toggle must not leave the wearer with hints hidden locally while
// the server (and the checkbox) still says ON: restore the presentation flag and the control.
test('a rejected av-hints toggle restores the presentation flag and checkbox to the server truth',async()=>{
 const page=open(memoryStorage(),{reject:reject409});
 await page.ready();
 assert.equal(page.get('av-hints').checked,true,'hydrated from the owner echo');
 page.get('av-hints').checked=false;
 await page.get('av-hints').onchange();await flush();
 assert.equal(page.calls.length,1,'the toggle still reaches the server first');
 assert.deepEqual(page.calls[0].patch,{autoVoiceTrigger:{hintsEnabled:false}});
 assert.equal(page.client.state.autoVoiceSettings.hintsEnabled,true,'a rejected post never mutates server state');
 assert.equal(page.presentationCalls.at(-1),true,'the presentation flag is restored to the server truth');
 assert.equal(page.get('av-hints').checked,true,'the checkbox is restored to the server truth');
 assert.match(page.get('error').textContent,/lens_settings_conflict/,'act() reports the rejection');
});

// The save path calls stopAutoVoice() (presentation=false) BEFORE the post when capture-affecting
// fields changed; a rejected post must restore the flag to the server truth, not leave it false.
test('a rejected av-save restores the presentation flag after the pre-post stopAutoVoice',async()=>{
 const page=open(memoryStorage(),{reject:reject409});
 await page.ready();
 // Dirty a capture-affecting field that is not phrase-blocked: switching av-language
 // without a matching-language phrase is now pre-blocked by av-save (N4c, 2026-10-18).
 page.get('av-preset').value='interview';
 page.get('av-hints').checked=false;
 await page.get('av-save').onclick();await flush();
 assert.equal(page.calls.length,1,'the save still reaches the server first');
 assert.equal(page.presentationCalls.at(-1),true,'a rejected save restores the server truth (was stopped pre-post)');
 assert.match(page.get('error').textContent,/lens_settings_conflict/,'act() reports the rejection');
});

// A read-only standalone device (eventOwner other) must not offer auto-voice save controls
// that can only be rejected by requireProducer; they also stay disabled before ready.
test('auto-voice save controls are disabled for non-owner and before ready',async()=>{
 const owner=open(memoryStorage());
 for(const id of ['av-save','av-reset','av-hints','av-mode'])
  assert.equal(owner.get(id).disabled,true,id+' is disabled before ready');
 await owner.ready();
 for(const id of ['av-save','av-reset','av-hints','av-mode'])
  assert.equal(owner.get(id).disabled,false,id+' is enabled on a ready owner page');

 const page=open(memoryStorage(),{eventOwner:'OTHER'});
 await page.ready();
 for(const id of ['av-save','av-reset','av-hints','av-mode'])
  assert.equal(page.get(id).disabled,true,id+' is disabled on a read-only standalone page');
});
