const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
// S24 regression guard for page-side auto-voice number validation: an invalid
// hintLines (integer 3..9) or hintChars (integer 200..500) in av-save must return
// BEFORE the :256 critical-change stopAutoVoice and BEFORE the lensSettings POST
// (mirrors LensDisplayPrefs.java:215 + StrictInteger). DISPLAY_APP_PATH points at
// a preimage (e.g. app.js.bak-*, no validation) for the RED proof.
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
 const nodes=new Map(),calls=[],presentation=[],stops=[];
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 let change=()=>{};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,audioAvailable:true,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensSettingsScope:'owner:fixture',lensSettingsVersion:1}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(v){presentation.push(v);},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},hints:async()=>{},relaySettings:async()=>{},
  // fake server: applies autoVoiceTrigger patches (partial merge; restoreDefaults -> defaults) then echoes state back
  lensSettings:async(patch,reset)=>{calls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   const av=patch?.autoVoiceTrigger;
   if(av)client.state.autoVoiceSettings=av.restoreDefaults?JSON.parse(JSON.stringify(AV_DEFAULTS)):JSON.parse(JSON.stringify({...(client.state.autoVoiceSettings||{}),...av}));
   change(client.state);
   return {testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(m){stops.push(m);},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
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
 return {get,client,calls,presentation,stops,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1,audioAvailable:true,role:'STANDALONE',
    autoVoiceSettings:JSON.parse(JSON.stringify(INITIAL)),autoVoiceRuntime:{state:'DISARMED'}},patch);change(client.state);await flush();await flush();},
  // a live server echo from another device: merge into autoVoiceSettings without any post
  async pushAv(patch={}){client.state.autoVoiceSettings={...(client.state.autoVoiceSettings||{}),...JSON.parse(JSON.stringify(patch))};change(client.state);await flush();await flush();}};
}

// mode ON + edited phrase means the :256 critical-change branch WOULD stop the
// running auto-voice; an invalid number must return before that stop and the POST.
async function armed(page){
 await page.ready({autoVoiceSettings:{...INITIAL,modeEnabled:true}});
 page.get('av-phrases').children[0].querySelector('input').value='edited phrase';
}
function rejected(page){
 assert.equal(page.calls.length,0,'no POST may leave the page');
 assert.deepEqual(page.presentation,[],'setAutoVoicePresentation(false) must not run');
 assert.equal(page.stops.length,0,'the running auto-voice must not be stopped');
 assert.ok(page.get('error').textContent.length>0,'a Korean range message is shown');
}

// S24 case 1: emptied av-lines (Number('')=0) + edited phrase -> page-side reject.
test('an emptied hint-lines rejects the save before the destructive stop',async()=>{
 const page=open(memoryStorage());
 await armed(page);
 page.get('av-lines').value='';
 await page.get('av-save').onclick();await flush();
 rejected(page);
});

// S24 case 2: fractional av-chars (250.5, StrictInteger rejects) -> page-side reject.
test('a fractional hint-chars rejects the save before the destructive stop',async()=>{
 const page=open(memoryStorage());
 await armed(page);
 page.get('av-chars').value='250.5';
 await page.get('av-save').onclick();await flush();
 rejected(page);
});

// S24 case 3: out-of-range av-lines (10 > 9) -> page-side reject.
test('an out-of-range hint-lines rejects the save before the destructive stop',async()=>{
 const page=open(memoryStorage());
 await armed(page);
 page.get('av-lines').value='10';
 await page.get('av-save').onclick();await flush();
 rejected(page);
});

// S24 case 4: valid 3/300 + edited phrase keeps today's flow - the critical-change
// stop still runs, exactly one POST carries the values, accepted hint re-shows.
test('a valid save still stops on a critical change then posts once',async()=>{
 const page=open(memoryStorage());
 await armed(page);
 page.get('av-lines').value='3';
 page.get('av-chars').value='300';
 await page.get('av-save').onclick();await flush();
 assert.equal(page.calls.length,1,'the valid save posts once');
 assert.deepEqual(page.presentation,[false,true],'the critical-change stop still runs before the accepted hint');
 const saved=page.calls[0].patch?.autoVoiceTrigger;
 assert.equal(saved?.hintLines,3);assert.equal(saved?.hintChars,300);
});
